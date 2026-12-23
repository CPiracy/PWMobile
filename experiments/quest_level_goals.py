"""Resolve mounted level thresholds independently of mission admission."""

import csv
import re

import tomlkit
from compile_quest_balance import Goal

_LEVEL_PATTERNS = {
    "CN": re.compile(r"(?:升到|升至|提升到|提升至|角色等级达到)\s*(?:([1-9]\d*)转\s*)?([1-9]\d*)级"),
    "EN": re.compile(
        r"(?:Reach|Character Reaches)\s+(?:(?:Ascended\s+|A)([1-9]\d*)\s+)?Lv\.\s*([1-9]\d*)"
        r"(?:\s+and\s+(?!.*\b(?:Reach|Lv)\b)[A-Za-z][A-Za-z ,'-]*)?",
        re.IGNORECASE,
    ),
}
_COLOR_SUFFIX = re.compile(r"\s*\[[0-9a-f]{6}\][^\[\]]*\[-\]\s*$", re.IGNORECASE)
_INVALID = object()


def _read_traces(root, locale, ids):
    """Read selected localized objective strings once and flag duplicate records.

    Args:
        root: Mounted resource root.
        locale: Language subdirectory.
        ids: Mission IDs to resolve.

    Returns:
        Objective text by ID, with malformed rows marked as invalid.
    """
    path = root / "UpdateResPackage" / "ResData" / locale / "Table" / "MisDictionary_JD.txt"
    if not path.is_file():
        return {}
    traces = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if any((reader.fieldnames or []).count(field) != 1 for field in ("Id", "TraceText0")):
            return dict.fromkeys(ids, _INVALID)
        for row in reader:
            raw = row["Id"] or ""
            if not raw.isdecimal() or (key := int(raw)) not in ids:
                continue
            traces[key] = (
                _INVALID if key in traces or None in row or row["TraceText0"] is None else row["TraceText0"].strip()
            )
    return traces


def _threshold(locale, trace):
    """Parse one explicit stage and level, excluding colored reward hints.

    Args:
        locale: Language used for matching the objective.
        trace: Localized text or a marker for an invalid row.

    Returns:
        A stage and level pair, or None for an unrecognized objective.
    """
    if trace is _INVALID:
        return None
    text = _COLOR_SUFFIX.sub("", trace).strip()
    if match := _LEVEL_PATTERNS[locale].fullmatch(text):
        stage, level = match.groups()
        return int(stage or 0), int(level)
    return None


def resolve_levels(root, goals):
    """Resolve level thresholds from the Chinese and English mounted objectives.

    A localized source must be recognized if present. Author settings are
    used only when both sources are absent. An isolated malformed or conflicting
    row leaves the other mission thresholds available for review.

    Args:
        root: Mounted numeric resource root.
        goals: Priced goal by mission ID.

    Returns:
        Stage, level, source and reason for each level objective.
    """
    ids = {key for key, goal in goals.items() if goal.kind == "reach_level"}
    if not ids:
        return {}
    sources = {locale: _read_traces(root, locale, ids) for locale in _LEVEL_PATTERNS}
    result = {}
    for key in ids:
        report = dict(stage=None, level=None, source=None, reason=None)
        values = {}
        for locale, traces in sources.items():
            trace = traces.get(key)
            if not trace:
                continue
            threshold = _threshold(locale, trace)
            if threshold is None:
                report["reason"] = f"unrecognized_{locale}"
                break
            values[locale] = threshold
            if locale == "EN" and re.search(r"\s+and\s+", _COLOR_SUFFIX.sub("", trace), re.IGNORECASE):
                report["additional_text"] = True
        if report["reason"] is None:
            if len(set(values.values())) > 1:
                report["reason"] = "locale_conflict"
            elif values:
                report["stage"], report["level"] = next(iter(values.values()))
                report["source"] = "+".join(values)
            elif goals[key].stage is not None and goals[key].level is not None:
                report.update(stage=goals[key].stage, level=goals[key].level, source="authored")
            else:
                report["reason"] = "missing_threshold"
        result[key] = report
    return result


def materialize_levels(document, root):
    """Expand priced level groups from mounted objectives in a generated TOML plan.

    Check all rows before editing the document. An additional objective can
    still supply a threshold to diagnostics, but never a level-only offer.

    Args:
        document: Editable copy of the author plan for this build.
        root: Mounted resource root used by the target world.

    Raises:
        ValueError: A threshold is ambiguous, incomplete, or already offered
            despite additional objective text.
    """
    rows = document["goals"]
    groups = {
        index: Goal.model_validate(row.unwrap()) for index, row in enumerate(rows) if row.get("kind") == "reach_level"
    }
    goals = {key: group for group in groups.values() for key in group.ids}
    facts = resolve_levels(root, goals)
    replacements = {}
    for index, group in groups.items():
        if (group.level is None) != (group.stage is None):
            raise ValueError(f"Incomplete level fallback for mission {group.ids[0]}")
        values = []
        for key in group.ids:
            fact = facts[key]
            if fact["reason"]:
                raise ValueError(f"Unverified level for mission {key}: {fact['reason']}")
            row = group.model_dump(exclude_unset=True, exclude={"ids", "level", "stage"})
            if fact.get("additional_text"):
                if str(key) in document["offers"]:
                    raise ValueError(f"Additional objective at level mission {key}")
            else:
                row.update(stage=fact["stage"], level=fact["level"])
            values.append({**row, "ids": [key]})
        if values != [rows[index].unwrap()]:
            replacements[index] = values
    for index, values in reversed(replacements.items()):
        del rows[index]
        for value in reversed(values):
            row = tomlkit.inline_table()
            row.update(value)
            rows.insert(index, row)
