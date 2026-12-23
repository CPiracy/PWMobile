"""Verify autonomous level milestones against mounted objective and progression sources."""

import csv
import re
from collections import defaultdict

from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_dialogues import mail_signals
from pwm.config.mission_letters import read_objective_labels, read_self_dialogue_groups

LEVEL_PATTERNS = {
    "CN": re.compile(r"(?:升到|升至|提升到|提升至|角色等级达到)\s*(?:([1-9]\d*)转\s*)?([1-9]\d*)级"),
    "EN": re.compile(
        r"(?:Reach|Character Reaches)\s+(?:(?:Ascended\s+|A)([1-9]\d*)\s+)?Lv\.\s*([1-9]\d*)"
        r"(?:\s+and\s+(?!.*\b(?:Reach|Lv)\b)[A-Za-z][A-Za-z ,'-]*)?",
        re.IGNORECASE,
    ),
}
COLOR_SUFFIX = re.compile(r"\s*\[[0-9a-f]{6}\][^\[\]]*\[-\]\s*$", re.IGNORECASE)
_INVALID = object()


def read_level_text(root, locale, ids, *, table="MisDictionary", column="TraceText0"):
    """Read selected localized objective strings once and flag duplicate records.

    Args:
        root: Mounted resource root.
        locale: Language subdirectory.
        ids: Reference IDs to resolve.
        table: Localized source table.
        column: Text field containing the objective.

    Returns:
        Objective text by ID, with malformed rows marked as invalid.
    """
    path = root / "UpdateResPackage" / "ResData" / locale / "Table" / f"{table}_JD.txt"
    if not path.is_file():
        return {}
    traces = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if any((reader.fieldnames or []).count(field) != 1 for field in ("Id", column)):
            return dict.fromkeys(ids, _INVALID)
        for row in reader:
            raw = row["Id"] or ""
            if not raw.isdecimal() or (key := int(raw)) not in ids:
                continue
            traces[key] = _INVALID if key in traces or None in row or row[column] is None else row[column].strip()
    return traces


def parse_level_threshold(locale, trace):
    """Parse one explicit stage and level, excluding colored reward hints.

    Args:
        locale: Language used for matching the objective.
        trace: Localized text or a marker for an invalid row.

    Returns:
        A stage and level pair, or None for an unrecognized objective.
    """
    if trace is _INVALID:
        return None
    text = COLOR_SUFFIX.sub("", trace).strip()
    if match := LEVEL_PATTERNS[locale].fullmatch(text):
        stage, level = match.groups()
        return int(stage or 0), int(level)
    return None


LEVEL_OFFSETS = (0, 120, 260, 420, 600)
LEVEL_LIMITS = (120, 140, 160, 180, 199)
_GROW_LABEL = {
    "CN": re.compile(r"等级达到(?:(转生|[1-4]转))?([1-9]\d*)级"),
    "EN": re.compile(r"Reach (?:(?:Ascended |A)([1-4]) )?Lv\.\s*([1-9]\d*)\.?", re.IGNORECASE),
}
_COLOR_TAG = re.compile(r"\[(?:[0-9a-f]{6}|-)\]", re.IGNORECASE)


def raw_level(stage, level):
    """Return the cumulative server level of a supported display stage and threshold.

    Args:
        stage: Displayed ascension stage, zero for ordinary levels.
        level: Positive displayed level within the stage.

    Returns:
        The corresponding cumulative server level.

    Raises:
        ValueError: The stage or level is outside the reviewed ranges.
    """
    if (
        type(stage) is not int
        or type(level) is not int
        or not 0 <= stage < len(LEVEL_OFFSETS)
        or not 1 <= level <= LEVEL_LIMITS[stage]
    ):
        raise ValueError("Unsupported level stage or threshold")
    return LEVEL_OFFSETS[stage] + level


def _grow_threshold(locale, label):
    """Parse an exact GrowWay level objective, excluding its color formatting."""
    if not isinstance(label, str) or not (match := _GROW_LABEL[locale].fullmatch(_COLOR_TAG.sub("", label).strip())):
        return None
    stage, level = match.groups()
    stage = 1 if stage == "转生" else int((stage or "0").rstrip("转"))
    return stage, int(level)


def read_level_offsets(root):
    """Verify cumulative level offsets from exact localized GrowWay level thresholds.

    Args:
        root: Mounted numeric resource tree.

    Returns:
        Display stages with two or more agreeing numeric threshold witnesses.
    """
    directory = root / "UpdateResPackage/ResData"
    if {p.parent for p in directory.glob("*/Table/GrowWay_JD.txt")} != {
        p.parent for p in directory.glob("*/Table/MisBase_JD.txt")
    }:
        return {}
    rows = localized_rows(
        root,
        "GrowWay",
        None,
        ("GrowLogicType", "GrowWayTaskType", "ShowLevel", *(f"Param{i}" for i in range(1, 6))),
        canonical_integers=True,
    )
    keys = {key for key, row in rows.items() if row["GrowLogicType"] == "29" and row["GrowWayTaskType"] == "2"}
    labels = {locale: read_level_text(root, locale, keys, table="GrowWay", column="Name") for locale in _GROW_LABEL}
    witnesses, rejected = defaultdict(set), set()
    for key in keys:
        values = [_grow_threshold(locale, labels[locale].get(key)) for locale in _GROW_LABEL]
        if any(value is None for value in values):
            return {}
        stage, level = values[0]
        if values[0] != values[1]:
            rejected.update(value[0] for value in values)
            continue
        row = rows[key]
        try:
            target = raw_level(stage, level)
        except ValueError:
            rejected.add(stage)
            continue
        if (
            int(row["Param1"]) != target
            or int(row["ShowLevel"]) != target - 1
            or any(int(row[f"Param{i}"]) != -1 for i in range(2, 6))
        ):
            rejected.add(stage)
            continue
        witnesses[stage].add(level)
    return {
        stage: LEVEL_OFFSETS[stage] for stage, levels in witnesses.items() if len(levels) >= 2 and stage not in rejected
    }


def personal_level_shape(pair, row):
    """Check the exact contact-free ordinary automatic level objective shape.

    Args:
        pair: Mounted mission and logic types.
        row: Mounted numeric action and primary placement fields.

    Returns:
        Whether the objective has one ordinary automatic level reference and no contact.
    """
    return (
        pair == (2, 8)
        and (row.get("AutoAccept"), row.get("AutoAcceptTrigerType"), row.get("AutoComit")) == ("1", "1", "0")
        and (row.get("LogicID0") or "").isdecimal()
        and int(row["LogicID0"]) > 0
        and all(row.get(field) in ("-1", "0") for field in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        and all(
            row.get(f"{prefix}{field}{suffix}") == "-1"
            for prefix, suffix in (("Acept", ""), ("Comit", ""), ("Tar", "0"))
            for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")
        )
        and all(row.get(field) == "0" for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
    )


_BASE_FLAGS = (
    "SubMisType",
    "ChapterID",
    "IsCanAskHelp",
    "IsFriendMis",
    "AddSpeedBuff",
    "MisGuideId",
    "StatisticsID",
    "MissionTrackType",
    *(f"MisStateNeedMove{i}" for i in range(1, 5)),
)
_EXTRA_TARGETS = tuple(
    f"Tar{field}{index}" for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ") for index in (1, 2)
)
_DICTIONARY_FLAGS = (
    "UsableItemID",
    "TipsId",
    "UnhideNpcDataID",
    "IsAutoSearch",
    "SearchMove",
    "IsAutoPickUp",
    "PrepareAutoPickupTime",
    "ShowPermanentEffect",
    "SkipComitUI",
    "AceptSoundID",
    "ComitSoundID",
    "OptSoundID",
    "TarPosIsFly1",
    "TarPosIsFly2",
)
_ZERO_DICTIONARY_FLAGS = (
    "IsAutoSearch",
    "SearchMove",
    "IsAutoPickUp",
    "PrepareAutoPickupTime",
    "ShowPermanentEffect",
    "SkipComitUI",
    "TarPosIsFly1",
    "TarPosIsFly2",
)
_DIALOGUE_COLUMNS = ("AceptDesc", "ComitDesc", "OptDesc")


def _alias_chain(members, catalog, facts, references):
    """Confirm that shared presentation IDs describe one unique increasing reward chain."""
    if any(key not in facts for key in members):
        return False
    bonus_ids = {int(references[key]["BonusID"]) for key in members}
    if len(bonus_ids) != len(members) or min(bonus_ids) <= 0:
        return False
    starts = [key for key in members if facts[key]["parent"] not in members]
    if len(starts) != 1:
        return False
    visited = set()
    key = starts[0]
    while key in members and key not in visited:
        visited.add(key)
        links = catalog[key][1]
        successor = links.get("NextMisID0")
        if successor not in members:
            return visited == members
        if (
            links != {"NextMisID0": successor}
            or facts[successor]["parent"] != key
            or facts[successor]["raw_level"] <= facts[key]["raw_level"]
        ):
            return False
        key = successor
    return False


def read_personal_level_sources(root, ids, *, catalog=None):
    """Verify direct, no-contact level reports and their exact cumulative thresholds.

    Args:
        root: Mounted numeric resource tree.
        ids: Reviewed level objective mission IDs.
        catalog: Previously verified localized mission graph.

    Returns:
        Requested mission IDs with numeric source evidence or a refusal reason.
    """
    requested = set(ids)
    if any(type(key) is not int or key <= 0 for key in requested):
        raise ValueError("Personal level sources require positive mission IDs")
    if not requested:
        return {}
    catalog = read_mission_links(root) if catalog is None else catalog
    result = {key: {"reason": "unsupported_shape"} for key in requested}
    selected = {key for key in requested if key in catalog and not catalog[key][0] and catalog[key][2] == (2, 8)}
    if not selected:
        return result
    references = localized_rows(root, "MisBase", None, ("RealMisId", "BonusID"), canonical_integers=True)
    aliases = defaultdict(set)
    for key, reference in references.items():
        if key in catalog and not catalog[key][0] and int(reference["RealMisId"]) > 0:
            aliases[int(reference["RealMisId"])].add(key)
    expanded = set(selected)
    for key in selected:
        expanded.update(aliases.get(int(references[key]["RealMisId"]), ()))
    expanded = {key for key in expanded if catalog[key][2] == (2, 8)}
    rows = read_mission_server_rows(root)
    placement = read_mission_contacts(root, expanded)
    base = localized_rows(root, "MisBase", expanded, ("AutoAcceptTrigerType", *_BASE_FLAGS), canonical_integers=True)
    dictionaries = localized_rows(
        root,
        "MisDictionary",
        expanded,
        (*_EXTRA_TARGETS, *_DICTIONARY_FLAGS, *_DIALOGUE_COLUMNS, "SkipAcceptUI", "AutoBattleAfterSearch"),
    )
    incoming = predecessor_links(catalog, expanded)
    paths = root / "UpdateResPackage/ResData"
    languages = {p.parent for p in paths.glob("*/Table/MisBase_JD.txt")}
    dialogues = sorted(paths.glob("*/Table/MisDialog_JD.txt"))
    dictionary_paths = sorted(paths.glob("*/Table/MisDictionary_JD.txt"))
    if not languages or {p.parent for p in dialogues} != languages or {p.parent for p in dictionary_paths} != languages:
        return result
    mail = mail_signals(root, expanded)
    counts = progress_counts(root, expanded)
    labels = read_objective_labels(dictionary_paths, expanded)
    refs = {int(row[field]) for row in dictionaries.values() for field in _DIALOGUE_COLUMNS if int(row[field]) > 0}
    groups = read_self_dialogue_groups(dialogues, refs)
    offsets = read_level_offsets(root)
    traces = {locale: read_level_text(root, locale, expanded) for locale in LEVEL_PATTERNS}
    facts = {}
    for key in expanded:
        row = rows[key] | placement[key] | base[key]
        dictionary = dictionaries[key]
        if (
            not personal_level_shape(catalog[key][2], row)
            or any(row[field] not in ("-1", "0") for field in _BASE_FLAGS)
            or key in mail
            or counts.get(key) != [1]
            or key not in labels
            or any(dictionary[field] != "-1" for field in _EXTRA_TARGETS)
            or any(dictionary[field] not in ("-1", "0") for field in _DICTIONARY_FLAGS)
            or any(dictionary[field] != "0" for field in _ZERO_DICTIONARY_FLAGS)
            or any(dictionary[field] not in ("0", "1") for field in ("SkipAcceptUI", "AutoBattleAfterSearch"))
            or not all(groups.get(int(dictionary[field])) for field in _DIALOGUE_COLUMNS)
            or len({dictionary[field] for field in _DIALOGUE_COLUMNS}) != 3
            or len(incoming[key]) != 1
        ):
            continue
        parent, columns = next(iter(incoming[key].items()))
        if catalog[parent][0] or columns != ["NextMisID0"] or catalog[parent][1] != {"NextMisID0": key}:
            continue
        texts = [traces[locale].get(key) for locale in LEVEL_PATTERNS]
        if not all(isinstance(text, str) for text in texts) or re.search(
            r"\s+and\s+", COLOR_SUFFIX.sub("", texts[1]), re.IGNORECASE
        ):
            continue
        thresholds = [parse_level_threshold(locale, traces[locale][key]) for locale in LEVEL_PATTERNS]
        if thresholds[0] is None or thresholds[0] != thresholds[1]:
            continue
        stage, level = thresholds[0]
        if stage not in offsets:
            continue
        try:
            target = raw_level(stage, level)
        except ValueError:
            continue
        facts[key] = {"reason": None, "stage": stage, "level": level, "raw_level": target, "parent": parent}
    for key in selected:
        if key not in facts:
            continue
        members = aliases.get(int(references[key]["RealMisId"]), ())
        if len(members) > 1 and not _alias_chain(members, catalog, facts, references):
            result[key] = {"reason": "presentation_alias_conflict"}
        else:
            result[key] = facts[key]
    return result
