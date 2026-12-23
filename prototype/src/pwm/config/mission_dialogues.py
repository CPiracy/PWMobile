"""Recognize mounted self-events that require a normal NPC conversation."""

import csv
import math
from collections import Counter, defaultdict

from pwm.config.mission_catalog import localized_rows, predecessor_links

_DIALOGUE_COLUMNS = tuple(f"MisID{index}" for index in range(1, 101))
_CONTACTS = (("Acept", ""), ("Tar", "0"), ("Comit", ""))
REVIEWED_DIALOGUE_TYPES = ((5, 3), (12, 3))
REPORT_ONLY_DIALOGUE_TYPES = ((2, 3), (3, 3), (5, 3), (12, 3))


def dialogue_event_npcs(mission_id, entry, fields):
    """Recognize the numeric shape of a manual conversation self-event.

    This only recognizes a candidate. NPC dialogue membership and any additional
    conditions must also be confirmed before enabling the event.

    Args:
        mission_id: Server mission with the proposed self-event.
        entry: Mounted client flag, successor links and mission type.
        fields: Validated action, trigger and contact fields for the mission.

    Returns:
        The positive giver and recipient NPC data IDs (without repetition), or None.
    """
    client, _, pair = entry
    if client or pair not in ((2, 3), (3, 3)) or int(fields["EventTriggerID"]) != mission_id:
        return None
    return manual_dialogue_contacts(fields)


def reviewed_dialogue_npcs(entry, fields):
    """Recognize the contact shape of an explicitly reviewed side story or guide dialogue."""
    client, _, pair = entry
    if client or pair not in REVIEWED_DIALOGUE_TYPES or int(fields["EventTriggerID"]) > 0:
        return None
    return manual_dialogue_contacts(fields)


def manual_dialogue_contacts(fields):
    """Return the giver and exact reporting NPC for a manual stationary conversation."""
    if (
        int(fields["AutoAccept"]) != 0
        or int(fields["AutoComit"]) != 0
        or int(fields["AutoAcceptTrigerType"]) != 1
        or any(int(fields[name]) > 0 for name in ("ScriptID", "LogicID1", "LogicID2"))
        or any(int(fields[name]) != 0 for name in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
    ):
        return None
    giver, target, recipient = [
        (
            int(fields[f"{prefix}NpcSceneID{suffix}"]),
            int(fields[f"{prefix}NpcDataID{suffix}"]),
            tuple(float(fields[f"{prefix}Pos{axis}{suffix}"]) for axis in "XYZ"),
        )
        for prefix, suffix in _CONTACTS
    ]
    scene, npc, point = giver
    if (
        scene <= 0
        or npc <= 0
        or recipient[0] != scene
        or recipient[1] <= 0
        or target != recipient
        or (npc == recipient[1] and giver != recipient)
        or any(
            not all(math.isfinite(value) for value in position) or position == (-1, -1, -1)
            for position in (point, recipient[2])
        )
    ):
        return None
    return tuple(dict.fromkeys((npc, recipient[1])))


_CONVERSATION_BASE_FLAGS = (
    "AddSpeedBuff",
    "IsCanAskHelp",
    "IsFriendMis",
    *(f"MisStateNeedMove{index}" for index in range(1, 5)),
)
_CONVERSATION_DICTIONARY_FLAGS = (
    "UsableItemID",
    "UnhideNpcDataID",
    "IsAutoPickUp",
    "PrepareAutoPickupTime",
    "IsAutoSearch",
    "SkipComitUI",
    *(f"TarNpc{field}{index}" for field in ("DataID", "SceneID") for index in (1, 2)),
    "TarPosIsFly1",
    "TarPosIsFly2",
)
_SECONDARY_POSITIONS = tuple(f"TarPos{axis}{index}" for axis in "XYZ" for index in (1, 2))
_PEACEFUL_NPC_FIELDS = (
    "NpcType",
    "ForceId",
    "CombatNPC",
    "IsBoss",
    "ScriptID",
    "SkillstrategyIndex",
    "MissionNpcFlag",
)


def mail_signals(root, keys):
    """Find missions carrying mail content, or missing localized mail evidence."""
    rejected = set()
    for path in sorted((root / "UpdateResPackage/ResData").glob("*/Table/MisBase_JD.txt")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            fields = ("AutoSendMailWriterName", "AutoSendMailContent")
            if not set(fields) <= set(reader.fieldnames or ()):
                return set(keys)
            found = set()
            for row in reader:
                if not row["Id"].isdecimal() or (key := int(row["Id"])) not in keys:
                    continue
                found.add(key)
                if any(row[field] is None or row[field].strip() not in ("", "-1", "0") for field in fields):
                    rejected.add(key)
            rejected.update(keys - found)
    return rejected


def additional_conversation_checks(root, catalog, contacts, *, automatic=False, stationary_walks=frozenset()):
    """Check mounted conditions and ordinary peaceful contacts in expanded conversations.

    Args:
        root: Mounted numeric catalog.
        catalog: Mission links and client flags.
        contacts: Candidate NPC data IDs by mission.
        automatic: Permit the acceptance UI hint for an automatic assignment.
        stationary_walks: Explicit mission IDs with verified stationary letter actors.

    Returns:
        Rejected mission IDs with a specific evidence or condition reason.
    """
    if not set(stationary_walks) <= contacts.keys() or (stationary_walks and not automatic):
        raise ValueError("Stationary walks must be selected automatic contacts")
    if not contacts:
        return {}
    keys = set(contacts)
    bases = localized_rows(root, "MisBase", keys, _CONVERSATION_BASE_FLAGS, optional=True)
    real = localized_rows(root, "MisBase", None, ("RealMisId",), optional=True, canonical_integers=True)
    real_counts = Counter(int(row["RealMisId"]) for key, row in real.items() if key in catalog and not catalog[key][0])
    dictionaries = localized_rows(
        root,
        "MisDictionary",
        keys,
        (*_CONVERSATION_DICTIONARY_FLAGS, *_SECONDARY_POSITIONS, "SkipAcceptUI", "AutoBattleAfterSearch", "SearchMove"),
        optional=True,
    )
    actors = localized_rows(
        root,
        "NpcAttr",
        {npc for npcs in contacts.values() for npc in npcs},
        _PEACEFUL_NPC_FIELDS,
        optional=True,
        canonical_integers=True,
    )
    mail = mail_signals(root, keys)
    rejected = {}
    for key, npcs in contacts.items():
        if key not in bases or key not in dictionaries or key not in real or any(npc not in actors for npc in npcs):
            rejected[key] = "dialogue_missing_evidence"
            continue
        row = dictionaries[key]
        real_id = int(real[key]["RealMisId"])
        if (
            any(int(value) > 0 for value in bases[key].values())
            or any(int(row[field]) > 0 for field in _CONVERSATION_DICTIONARY_FLAGS)
            or any(float(row[field]) != -1 for field in _SECONDARY_POSITIONS)
            or int(row["SkipAcceptUI"]) not in ((0, 1) if automatic else (0,))
            or int(row["AutoBattleAfterSearch"]) not in (0, 1)
            or int(row["SearchMove"]) not in (0, 1)
            or (real_id > 0 and real_counts[real_id] != 1)
            or key in mail
        ):
            rejected[key] = "dialogue_additional_condition"
            continue
        if any(
            actors[npc]["NpcType"] != "0"
            or actors[npc]["ForceId"] != "1"
            or actors[npc]["CombatNPC"] not in (("0", "1") if key in stationary_walks else ("0",))
            or actors[npc]["IsBoss"] != "0"
            or int(actors[npc]["ScriptID"]) > 0
            or int(actors[npc]["SkillstrategyIndex"]) > 0
            or int(actors[npc]["MissionNpcFlag"]) > 0
            for npc in npcs
        ):
            rejected[key] = "dialogue_actor_condition"
    return rejected


def dialogue_membership(root, contacts):
    """Return missions listed by every required NPC in all mounted languages."""
    if not contacts:
        return set()
    directory = root / "UpdateResPackage/ResData"
    languages = {path.parent.parent for path in directory.glob("*/Table/MisBase_JD.txt")}
    if not languages or any(
        {path.parent.parent for path in directory.glob(f"*/Table/{table}_JD.txt")} != languages
        for table in ("MisDictionary", "NpcAttr", "NpcDialog")
    ):
        raise ValueError("Missing or inconsistent dialogue catalog languages")
    actors = localized_rows(
        root,
        "NpcAttr",
        {npc for npcs in contacts.values() for npc in npcs},
        ("DialogID",),
        optional=True,
        canonical_integers=True,
    )
    dialogue_ids = {int(row["DialogID"]) for row in actors.values() if int(row["DialogID"]) > 0}
    dialogs = (
        localized_rows(root, "NpcDialog", dialogue_ids, _DIALOGUE_COLUMNS, optional=True, canonical_integers=True)
        if dialogue_ids
        else {}
    )
    return {
        key
        for key, npcs in contacts.items()
        if all(npc in actors and str(key) in dialogs.get(int(actors[npc]["DialogID"]), {}).values() for npc in npcs)
    }


def review_dialogue_events(root, catalog, fields, candidates):
    """Verify NPC-to-dialogue membership for all candidate self-events together.

    Read only the numeric actor and dialogue columns. Each catalog locale must
    provide the same selected records, so a missing table or conflicting
    translation cannot silently authorize a quest.

    Args:
        root: Mounted catalog root.
        catalog: Validated mission links and type pairs.
        fields: Combined numeric source, trigger and contact fields by mission.
        candidates: Explicitly selected mission IDs to verify.

    Returns:
        Refusal reasons by mission ID, excluding verified conversations.

    Raises:
        ValueError: A mounted table is missing or inconsistent across locales.
    """
    contacts = {
        key: npcs for key in candidates if (npcs := dialogue_event_npcs(key, catalog[key], fields[key])) is not None
    }
    rejected = {key: "dialogue_condition" for key in candidates if key not in contacts}
    if not contacts:
        return rejected
    verified = dialogue_membership(root, contacts)
    rejected.update({key: "dialogue_condition" for key in contacts.keys() - verified})
    expanded = {
        key: npcs
        for key, npcs in contacts.items()
        if key not in rejected and (catalog[key][2] != (2, 3) or len(npcs) > 1)
    }
    rejected.update(additional_conversation_checks(root, catalog, expanded))
    return rejected


def mounted_dialogue_events(root, catalog, fields, candidates):
    """Return only explicit conversation events with matching localized evidence."""
    return frozenset(set(candidates) - review_dialogue_events(root, catalog, fields, candidates).keys())


def dialogue_line_groups(root, keys):
    """Read the agreeing numeric speaker groups for the selected dialogue references.

    Args:
        root: Mounted numeric catalog.
        keys: Referenced positive dialogue group IDs.

    Returns:
        Valid, agreeing groups indexed by group ID.
    """
    directory = root / "UpdateResPackage/ResData"
    languages = {path.parent.parent for path in directory.glob("*/Table/MisBase_JD.txt")}
    paths = sorted(directory.glob("*/Table/MisDialog_JD.txt"))
    if not languages or {path.parent.parent for path in paths} != languages:
        return {}
    fields = ("Id", "SpeakerType", "SpeakerID")
    reference = None
    valid = set(keys)
    for path in paths:
        groups = defaultdict(list)
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            if not {"GroupID", *fields} <= set(reader.fieldnames or ()):
                return {}
            for row in reader:
                if (row["Id"] or "").startswith("#"):
                    continue
                group = row["GroupID"] or ""
                if not group.isdecimal() or (key := int(group)) not in keys:
                    continue
                try:
                    groups[key].append(tuple(int(row[field]) for field in fields))
                except (TypeError, ValueError):
                    valid.discard(key)
        rows = {key: sorted(lines) for key, lines in groups.items()}
        valid.intersection_update(key for key, lines in rows.items() if len(lines) == len({line[0] for line in lines}))
        if reference is None:
            reference = rows
        else:
            valid.intersection_update({key for key in valid if rows.get(key) == reference.get(key)})
    return {key: reference[key] for key in valid}


def dialogue_line_speakers(root, contacts):
    """Require each reviewed accept, report and option group to address its mounted NPC."""
    if not contacts:
        return set()
    fields = ("AceptDesc", "ComitDesc", "OptDesc")
    refs = localized_rows(root, "MisDictionary", set(contacts), fields, optional=True)
    groups = dialogue_line_groups(
        root, {int(value) for row in refs.values() for value in row.values() if int(value) > 0}
    )
    verified = set()
    for key, npcs in contacts.items():
        if key not in refs:
            continue
        speakers = (npcs[0], npcs[-1], npcs[0])
        for field, npc in zip(fields, speakers, strict=True):
            actual = {tuple(line[1:]) for line in groups.get(int(refs[key][field]), ())}
            if (0, npc) not in actual or actual - {(0, npc), (1, -1)}:
                break
        else:
            verified.add(key)
    return verified


def review_manual_dialogues(root, catalog, fields, candidates):
    """Require explicit dialogue approval and a single unconditional server predecessor.

    Args:
        root: Mounted numeric catalog.
        catalog: Complete mission links and type pairs.
        fields: Numeric source conditions and contacts by mission.
        candidates: Explicitly reviewed server mission IDs.

    Returns:
        Refusal reasons by mission ID, excluding verified conversations.
    """
    if not candidates:
        return {}
    incoming = predecessor_links(catalog, candidates)
    rejected, contacts = {}, {}
    for key in candidates:
        edges = incoming[key]
        parent = next(iter(edges), None)
        if (
            len(edges) != 1
            or catalog[parent][0]
            or edges[parent] != ["NextMisID0"]
            or catalog[parent][1] != {"NextMisID0": key}
            or parent == key
        ):
            rejected[key] = "reviewed_dialogue_dependency"
        elif (npcs := reviewed_dialogue_npcs(catalog[key], fields[key])) is None:
            rejected[key] = "reviewed_dialogue_condition"
        else:
            contacts[key] = npcs
    members = dialogue_membership(root, contacts)
    rejected.update({key: "dialogue_condition" for key in contacts.keys() - members})
    matched = {key: contacts[key] for key in members}
    rejected.update(additional_conversation_checks(root, catalog, matched))
    approved_contacts = {key: npcs for key, npcs in matched.items() if key not in rejected}
    lines = dialogue_line_speakers(root, approved_contacts)
    rejected.update({key: "reviewed_dialogue_lines" for key in approved_contacts.keys() - lines})
    return rejected


def report_only_dialogue_contacts(entry, fields):
    """Recognize manual or automatic reports whose mounted target is absent.

    Args:
        entry: Mounted mission client flag, links and type pair.
        fields: Numeric mission references, triggers and contacts.

    Returns:
        The ordered giver and recipient NPC IDs for manual acceptance or the
        recipient alone for automatic acceptance, or None for an incompatible shape.
    """
    client, _, pair = entry
    automatic = fields["AutoAccept"] == "1"
    if (
        client
        or pair not in REPORT_ONLY_DIALOGUE_TYPES
        or fields["AutoAccept"] not in ("0", "1")
        or fields["AutoAcceptTrigerType"] != "1"
        or fields["AutoComit"] != "0"
        or any(int(fields[name]) > 0 for name in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        or any(int(fields[name]) != 0 for name in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
        or any(float(fields[f"Tar{name}0"]) != -1 for name in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"))
    ):
        return None
    giver, recipient = [
        (
            int(fields[f"{prefix}NpcSceneID"]),
            int(fields[f"{prefix}NpcDataID"]),
            tuple(float(fields[f"{prefix}Pos{axis}"]) for axis in "XYZ"),
        )
        for prefix in ("Acept", "Comit")
    ]
    scene, npc, position = recipient
    if scene <= 0 or npc <= 0 or not _report_position(position):
        return None
    if automatic:
        return (npc,) if giver == (-1, -1, (-1, -1, -1)) else None
    if giver[0] != scene or giver[1] <= 0 or not _report_position(giver[2]) or (giver[1] == npc and giver != recipient):
        return None
    return giver[1], npc


def _report_position(position):
    """Check a complete finite numeric NPC contact without correcting it."""
    return position != (0, 0, 0) and all(math.isfinite(value) and value != -1 for value in position)


def report_only_dialogue_npc(entry, fields):
    """Return the delivery NPC of a compatible report-only conversation."""
    contacts = report_only_dialogue_contacts(entry, fields)
    return contacts[-1] if contacts else None


def manual_report_client_contacts(root, fields, candidates):
    """Check whether a manual dialogue has unconditional mounted client NPCs.

    Preserve ordinary static scene actors when no ClientNpc row describes them.
    A conditional actor in either role must remain held even if a local scene
    profile already contains that actor.

    Args:
        root: Mounted numeric resource directory.
        fields: Verified contact fields indexed by manual mission ID.
        candidates: Manual report-only mission IDs.

    Returns:
        Mapping to independently confirmed unconditional NPC IDs, or None for
        conflicting placement, lifecycle or incomplete localized evidence.
    """
    if not candidates:
        return {}
    directory = root / "UpdateResPackage/ResData"
    if {p.parent for p in directory.glob("*/Table/ClientNpc_JD.txt")} != {
        p.parent for p in directory.glob("*/Table/MisBase_JD.txt")
    }:
        return dict.fromkeys(candidates)
    unconditional = {
        "CreateMisId": "-1",
        "CreateMisState": "-1",
        "RemoveMisId": "-1",
        "RemoveMisState": "-1",
        "QiYuTargetID": "-1",
        "CreatType": "0",
        "NoCutOut": "0",
        "FellowDistance": "-1",
        "FellowDir": "-1",
        "ForbidSceneType0": "-1",
        "ForbidSceneType1": "-1",
        "ForbidSceneType2": "-1",
        "MinCreateDate": "-1",
        "MaxCreateDate": "-1",
    }
    rows = localized_rows(
        root, "ClientNpc", None, ("DataID", "FlyDataID", "SceneID", "PosX", "PosY", "PosZ", "FlyStat", *unconditional)
    )
    by_contact = defaultdict(list)
    for row in rows.values():
        by_contact[int(row["SceneID"]), int(row["DataID"])].append(row)
    result = {}
    for key in candidates:
        confirmed = set()
        for prefix in ("Acept", "Comit"):
            placement = fields[key]
            city, npc = (int(placement[f"{prefix}{name}"]) for name in ("NpcSceneID", "NpcDataID"))
            point = tuple(float(placement[f"{prefix}Pos{axis}"]) for axis in "XYZ")
            matches = by_contact[city, npc]
            if (
                any(
                    any(row[name] != value for name, value in unconditional.items())
                    or int(row["FlyDataID"]) not in (-1, npc)
                    or int(row["FlyStat"]) not in (-1, 0)
                    or tuple(float(row[f"Pos{axis}"]) for axis in "XYZ") != point
                    for row in matches
                )
                or len(matches) > 1
            ):
                confirmed = None
                break
            if matches:
                confirmed.add(npc)
        result[key] = confirmed
    return result


def report_only_guest_speakers(root, catalog, fields, guests):
    """Verify a passive participant in the report group following a letter.

    Args:
        root: Mounted numeric resource directory.
        catalog: Complete mission links and type pairs.
        fields: Original numeric report contacts by mission.
        guests: Mission IDs mapped to the letter, extra actor, and dialogue line IDs.

    Returns:
        Mission IDs whose additional speaker is a verified stationary participant.
    """
    if not guests:
        return set()
    from pwm.config.mission_letters import read_letter_sources

    actors = localized_rows(
        root, "NpcAttr", {npc for _, npc, _ in guests.values()}, _PEACEFUL_NPC_FIELDS, optional=True
    )
    passive = {
        npc
        for npc, row in actors.items()
        if row["NpcType"] == "0"
        and row["ForceId"] == "1"
        and row["CombatNPC"] == "0"
        and row["IsBoss"] == "0"
        and all(int(row[field]) <= 0 for field in ("ScriptID", "SkillstrategyIndex", "MissionNpcFlag"))
    }
    if not passive:
        return set()
    queues = localized_rows(root, "NpcAttr", passive, ("DefaultSkillQueue",), optional=True)
    pending = {
        key: (parent, npc, lines)
        for key, (parent, npc, lines) in guests.items()
        if npc in queues and int(queues[npc]["DefaultSkillQueue"]) <= 0 and catalog[key][1].keys() == {"NextMisID0"}
    }
    if not pending:
        return set()
    directory = root / "UpdateResPackage/ResData"
    if {p.parent for p in directory.glob("*/Table/ClientNpc_JD.txt")} != {
        p.parent for p in directory.glob("*/Table/MisBase_JD.txt")
    }:
        return set()
    letters = read_letter_sources(root, {parent for parent, _, _ in pending.values()}, catalog=catalog)
    expected = {
        "QiYuTargetID": "-1",
        "CreatType": "0",
        "NoCutOut": "0",
        "FellowDistance": "-1",
        "FellowDir": "-1",
        "ForbidSceneType0": "-1",
        "ForbidSceneType1": "-1",
        "ForbidSceneType2": "-1",
        "MinCreateDate": "-1",
        "MaxCreateDate": "-1",
    }
    rows = localized_rows(
        root,
        "ClientNpc",
        None,
        (
            "DataID",
            "FlyDataID",
            "SceneID",
            "PosX",
            "PosY",
            "PosZ",
            "FlyStat",
            "CreateMisId",
            "RemoveMisId",
            "CreateMisState",
            "RemoveMisState",
            *expected,
        ),
    )
    effects = localized_rows(
        root,
        "MisDialog",
        {line for _, _, lines in pending.values() for line in lines},
        ("CameraType", "LifeTime", "SoundID", "EffectID", "AnimID", "IsBlank"),
        optional=True,
    )
    verified = set()
    for key, (parent, npc, lines) in pending.items():
        scene = int(fields[key]["ComitNpcSceneID"])
        candidates = [
            row for row in rows.values() if int(row["DataID"]) == npc and int(row["CreateMisId"]) in (parent, key)
        ]
        if letters[parent]["reason"] is not None or len(candidates) != 1:
            continue
        row = candidates[0]
        if (
            int(row["SceneID"]) != scene
            or int(row["FlyDataID"]) not in (-1, npc)
            or int(row["FlyStat"]) not in (-1, 0)
            or row["CreateMisState"] not in ("1", "2")
            or int(row["RemoveMisId"]) != catalog[key][1]["NextMisID0"]
            or row["RemoveMisState"] != "2"
            or not _report_position(tuple(float(row[f"Pos{axis}"]) for axis in "XYZ"))
            or any(row[field] != value for field, value in expected.items())
        ):
            continue
        if all(
            line in effects
            and int(effects[line]["CameraType"]) in (0, 1)
            and int(effects[line]["LifeTime"]) >= 0
            and effects[line]["IsBlank"] == "0"
            and all(int(effects[line][name]) in (-1, 0) for name in ("SoundID", "EffectID", "AnimID"))
            for line in lines
        ):
            verified.add(key)
    return verified


def review_report_only_dialogues(root, catalog, fields, candidates):
    """Verify report-only conversations with their original acceptance contact.

    The report group must address its exact NPC and optionally the player. A
    verified letter may have an additional stationary passive participant in
    the report group. The automatic acceptance group is the player's own dialogue. A manual entry
    requires both acceptance and option groups to address its mounted giver.
    No quest action is implied by absent target coordinates.

    Args:
        root: Mounted numeric resource directory.
        catalog: Validated mission graph.
        fields: Mission reference, trigger and contact fields by candidate ID.
        candidates: Explicitly selected report-only candidate IDs.

    Returns:
        Refusal reasons by mission ID, excluding verified report contacts.
    """
    if not candidates:
        return {}
    incoming = predecessor_links(catalog, candidates)
    rejected, contacts = {}, {}
    for key in candidates:
        edges = incoming[key]
        parent = next(iter(edges), None)
        if (
            len(edges) != 1
            or catalog[parent][0]
            or edges[parent] != ["NextMisID0"]
            or catalog[parent][1] != {"NextMisID0": key}
            or parent == key
        ):
            rejected[key] = "report_only_dialogue_dependency"
        elif (npcs := report_only_dialogue_contacts(catalog[key], fields[key])) is None:
            rejected[key] = "report_only_dialogue_condition"
        else:
            contacts[key] = npcs
    members = dialogue_membership(root, contacts)
    rejected.update({key: "report_only_dialogue_membership" for key in contacts.keys() - members})
    ordinary = {key: contacts[key] for key in members}
    for automatic in (False, True):
        selected = {key: npcs for key, npcs in ordinary.items() if fields[key]["AutoAccept"] == str(int(automatic))}
        rejected.update(additional_conversation_checks(root, catalog, selected, automatic=automatic))
    approved = ordinary.keys() - rejected.keys()
    manual = {key for key in approved if fields[key]["AutoAccept"] == "0"}
    presence = manual_report_client_contacts(root, fields, manual)
    rejected.update({key: "report_only_dialogue_actor_lifecycle" for key, npcs in presence.items() if npcs is None})
    approved = ordinary.keys() - rejected.keys()
    if not approved:
        return rejected
    group_fields = ("AceptDesc", "ComitDesc", "OptDesc")
    refs = localized_rows(
        root,
        "MisDictionary",
        approved,
        (*group_fields, "AutoBattleAfterSearch", "ShowPermanentEffect", "InUnAceptList"),
        optional=True,
        canonical_integers=True,
    )
    groups = dialogue_line_groups(
        root, {int(row[name]) for row in refs.values() for name in group_fields if int(row[name]) > 0}
    )
    scenes = localized_rows(
        root,
        "SceneClass",
        {int(fields[key]["ComitNpcSceneID"]) for key in approved},
        ("Type", "CopySceneID"),
        optional=True,
        canonical_integers=True,
    )
    guests = {}
    for key in approved & refs.keys():
        if fields[key]["AutoAccept"] != "1":
            continue
        report = groups.get(int(refs[key]["ComitDesc"]), ())
        other = {tuple(line[1:]) for line in report} - {(1, -1), (0, contacts[key][-1])}
        if len(other) == 1:
            speaker_type, npc = next(iter(other))
            if speaker_type == 0 and npc > 0:
                lines = [line[0] for name in group_fields for line in groups.get(int(refs[key][name]), ())]
                guests[key] = (next(iter(incoming[key])), npc, lines)
    verified_guests = report_only_guest_speakers(root, catalog, fields, guests)
    for key in approved:
        row = refs.get(key)
        scene = scenes.get(int(fields[key]["ComitNpcSceneID"]))
        if (
            row is None
            or row["AutoBattleAfterSearch"] != "0"
            or row["ShowPermanentEffect"] != "0"
            or row["InUnAceptList"] != "1"
            or scene is None
            or scene["Type"] not in ("0", "1")
            or int(scene["CopySceneID"]) > 0
        ):
            rejected[key] = "report_only_dialogue_additional_condition"
            continue
        player, recipient = (1, -1), (0, contacts[key][-1])
        accept, report, option = ({tuple(line[1:]) for line in groups.get(int(row[name]), ())} for name in group_fields)
        if fields[key]["AutoAccept"] == "1":
            entry_ok = accept == {player} and option and not option - {player, recipient}
        else:
            giver = (0, contacts[key][0])
            entry_ok = giver in accept and giver in option and not (accept | option) - {player, giver}
        if not entry_ok or recipient not in report or (report - {player, recipient} and key not in verified_guests):
            rejected[key] = "report_only_dialogue_lines"
    return rejected
