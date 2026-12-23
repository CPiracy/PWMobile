"""Bind reviewed quest letters to mounted nonphysical dialogue sources."""

import csv
from collections import defaultdict

from pwm.config.mission_catalog import localized_rows, predecessor_links, progress_counts, read_mission_links
from pwm.config.mission_dialogues import mail_signals

_BASE_CONDITIONS = (
    "SubMisType",
    "ScriptID",
    "LogicID1",
    "LogicID2",
    "EventTriggerID",
    "IsCanAskHelp",
    "IsFriendMis",
    "RealMisId",
    "ChapterID",
    "StatisticsID",
    "MissionTrackType",
    "MisGuideId",
    "AddSpeedBuff",
    *(f"MisStateNeedMove{index}" for index in range(1, 5)),
)
_CONTACTS = (("Acept", ""), ("Comit", ""), ("Tar", "0"), ("Tar", "1"), ("Tar", "2"))
_CONTACT_FIELDS = tuple(
    f"{prefix}{field}{suffix}"
    for prefix, suffix in _CONTACTS
    for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")
)
_DICTIONARY_CONDITIONS = (
    "UsableItemID",
    "UnhideNpcDataID",
    "TipsId",
    "AceptSoundID",
    "ComitSoundID",
    "OptSoundID",
    "IsAutoSearch",
    "AutoBattleAfterSearch",
    "SkipComitUI",
    "IsAutoPickUp",
    "PrepareAutoPickupTime",
    "ShowPermanentEffect",
    "AceptIsFly",
    "ComitIsFly",
    *(f"TarPosIsFly{index}" for index in range(3)),
)
_GROUP_FIELDS = ("AceptDesc", "ComitDesc", "OptDesc")
_LINE_FIELDS = ("Id", "CameraType", "SpeakerType", "SpeakerID", "LifeTime", "SoundID", "EffectID", "AnimID", "IsBlank")


def read_objective_labels(paths, keys):
    """Require a description and a single nonempty objective label in every locale.

    Args:
        paths: Localized mission dictionary files.
        keys: Selected mission IDs.

    Returns:
        Mission IDs whose required labels agree in presence across locales.
    """
    required = ("MainUIDec", "TraceText0")
    secondary = ("TraceText1", "TraceText2")
    valid = set(keys)
    for path in paths:
        present = set()
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
            headers = reader.fieldnames or []
            if any(headers.count(field) != 1 for field in ("Id", *required, *secondary)):
                return set()
            for row in reader:
                raw = row["Id"] or ""
                if not raw.isdecimal() or (key := int(raw)) not in valid:
                    continue
                if all((row[field] or "").strip() not in ("", "-1", "0") for field in required) and not any(
                    (row[field] or "").strip() for field in secondary
                ):
                    present.add(key)
        valid.intersection_update(present)
    return valid


def read_self_dialogue_groups(paths, keys):
    """Return agreeing numeric line IDs for self-only, effect-free dialogue groups.

    Args:
        paths: Localized mission dialogue files.
        keys: Selected numeric dialogue group IDs.

    Returns:
        Validated line IDs by group, omitting conflicting or invalid references.
    """
    reference = None
    valid = set(keys)
    for path in paths:
        groups = defaultdict(list)
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
            headers = reader.fieldnames or []
            if any(headers.count(field) != 1 for field in ("GroupID", "Content", *_LINE_FIELDS)):
                return {}
            seen = {}
            for row in reader:
                if (row["Id"] or "").startswith("#"):
                    continue
                group = row["GroupID"] or ""
                key = int(group) if group.isdecimal() else None
                raw_id = row["Id"] or ""
                if raw_id.isdecimal():
                    identifier = int(raw_id)
                    if identifier in seen:
                        valid.discard(seen[identifier])
                        valid.discard(key)
                    seen[identifier] = key
                if key not in valid:
                    continue
                try:
                    line = tuple(int(row[field]) for field in _LINE_FIELDS)
                    identifier, camera, speaker, actor, lifetime, sound, effect, animation, blank = line
                    if (
                        None in row
                        or identifier <= 0
                        or camera not in (0, 1)
                        or (speaker, actor) != (1, -1)
                        or lifetime < 0
                        or any(value not in (-1, 0) for value in (sound, effect, animation))
                        or blank != 0
                        or (row["Content"] or "").strip() in ("", "-1", "0")
                    ):
                        raise ValueError
                except (TypeError, ValueError):
                    valid.discard(key)
                    continue
                groups[key].append(line)
        rows = {key: sorted(groups[key]) for key in valid}
        if reference is None:
            reference = rows
        else:
            valid.intersection_update(key for key in valid if rows[key] == reference.get(key))
    return {key: [line[0] for line in reference[key]] for key in valid}


def read_letter_sources(root, ids, *, catalog=None):
    """Verify numeric dialogue sources for independently reviewed read-message goals.

    Trigger 11 also covers other activities. The caller must select only goals
    already reviewed as letters and independently establish their admission.
    The verified source is a quest dialogue; actual mailbox delivery requires a
    different rule. Text content is never included in the returned evidence.

    Args:
        root: Mounted numeric resource directory.
        ids: Mission IDs selected by the authored read-message goals.
        catalog: Previously verified localized mission links, if available.

    Returns:
        A record for every requested mission, with an explicit refusal or the
        exact dialogue groups, line IDs, and admission references. An empty
        option group is allowed only if its absence agrees across locales.

    Raises:
        ValueError: Identifiers or mounted localized numeric data are inconsistent.
    """
    ids = tuple(ids)
    if any(type(key) is not int or key <= 0 for key in ids):
        raise ValueError("Letters require positive mission IDs")
    ids = set(ids)
    if not ids:
        return {}
    if catalog is None:
        catalog = read_mission_links(root)
    candidates = ids & catalog.keys()
    result = {key: {"reason": "unknown_mission"} for key in ids}
    if not candidates:
        return result
    directory = root / "UpdateResPackage/ResData"
    paths = {
        table: sorted(directory.glob(f"*/Table/{table}_JD.txt")) for table in ("MisBase", "MisDictionary", "MisDialog")
    }
    languages = {path.parent.parent for path in paths["MisBase"]}
    if not languages or any({path.parent.parent for path in members} != languages for members in paths.values()):
        raise ValueError("Missing or inconsistent letter catalog languages")

    bases = localized_rows(
        root,
        "MisBase",
        candidates,
        ("AutoAccept", "AutoAcceptTrigerType", "AutoComit", "LogicID0", "LimitID", *_BASE_CONDITIONS),
        canonical_integers=True,
    )
    dictionaries = localized_rows(
        root,
        "MisDictionary",
        candidates,
        (*_GROUP_FIELDS, *_CONTACT_FIELDS, *_DICTIONARY_CONDITIONS, "SkipAcceptUI", "SearchMove", "InUnAceptList"),
    )
    groups = read_self_dialogue_groups(
        paths["MisDialog"],
        {int(row[field]) for row in dictionaries.values() for field in _GROUP_FIELDS if int(row[field]) > 0},
    )
    counts = progress_counts(root, candidates)
    labels = read_objective_labels(paths["MisDictionary"], candidates)
    mailbox = mail_signals(root, candidates)
    incoming = predecessor_links(catalog, candidates)
    for key in sorted(candidates):
        base, dictionary = bases[key], dictionaries[key]
        client, _, pair = catalog[key]
        accept, completion, option = (int(dictionary[field]) for field in _GROUP_FIELDS)
        if (
            client
            or pair[1] != 3
            or (base["AutoAccept"], base["AutoAcceptTrigerType"], base["AutoComit"]) != ("1", "11", "0")
        ):
            result[key] = {"reason": "unsupported_shape"}
        elif (
            int(base["LimitID"]) <= 0
            or int(base["LogicID0"]) <= 0
            or any(int(base[field]) not in (-1, 0) for field in _BASE_CONDITIONS)
        ):
            result[key] = {"reason": "additional_condition"}
        elif key in mailbox:
            result[key] = {"reason": "mailbox_delivery"}
        elif (
            any(float(dictionary[field]) != -1 for field in _CONTACT_FIELDS)
            or any(int(dictionary[field]) not in (-1, 0) for field in _DICTIONARY_CONDITIONS)
            or any(int(dictionary[field]) not in (0, 1) for field in ("SkipAcceptUI", "SearchMove", "InUnAceptList"))
        ):
            result[key] = {"reason": "physical_or_item_condition"}
        elif counts.get(key) != [1] or key not in labels:
            result[key] = {"reason": "unverified_read_objective"}
        elif (
            accept == completion
            or not groups.get(accept)
            or not groups.get(completion)
            or option < -1
            or (option > 0 and option not in groups)
            or option in (accept, completion)
        ):
            result[key] = {"reason": "unverified_dialogue"}
        else:
            result[key] = {
                "reason": None,
                "source": "quest_dialogue",
                "logic_id": int(base["LogicID0"]),
                "limit_id": int(base["LimitID"]),
                "trigger": 11,
                "parents": sorted(incoming[key]),
                "skip_accept_ui": int(dictionary["SkipAcceptUI"]),
                "accept_group": accept,
                "completion_group": completion,
                "option_group": option,
                "accept_lines": groups[accept],
                "completion_lines": groups[completion],
                "option_lines": groups.get(option, []),
            }
    return result
