"""Resolve mounted level thresholds independently of mission admission."""

import re

import tomlkit
from compile_quest_balance import Goal

from pwm.config.mission_levels import COLOR_SUFFIX, LEVEL_PATTERNS, parse_level_threshold, read_level_text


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
    sources = {locale: read_level_text(root, locale, ids) for locale in LEVEL_PATTERNS}
    result = {}
    for key in ids:
        report = dict(stage=None, level=None, source=None, reason=None)
        values = {}
        for locale, traces in sources.items():
            trace = traces.get(key)
            if not trace:
                continue
            threshold = parse_level_threshold(locale, trace)
            if threshold is None:
                report["reason"] = f"unrecognized_{locale}"
                break
            values[locale] = threshold
            if locale == "EN" and re.search(r"\s+and\s+", COLOR_SUFFIX.sub("", trace), re.IGNORECASE):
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
