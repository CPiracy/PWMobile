#!/usr/bin/env python3
"""Compare event calendars in mounted localized tables at a world clock reading."""

import argparse
import json
from datetime import datetime
from pathlib import Path

from pwm.config.mission_catalog import localized_rows

HOLIDAY_FIELDS = (
    "ActivitySpecialType",
    "ActivityGroupTimeFlag",
    "EntranceId",
    "DateLimitStart",
    "DateLimitEnd",
    "TimeLimitStart1",
    "TimeLimitEnd1",
    "TimeLimitStart2",
    "TimeLimitEnd2",
    "DescId",
)
SHADOW_DATES = (
    "StartDate",
    "CopySceneEndDate",
    "RewardDate",
    "EndDate",
    "ClearRankDate",
)


def ordered_dates(row, fields):
    """Read calendar stamps without applying a host time zone.

    Args:
        row: Schedule record from a localized table.
        fields: Date columns in their expected chronological order.

    Returns:
        Civil datetimes, one per named column.

    Raises:
        ValueError: A stamp is malformed or the phases run backwards.
    """
    dates = []
    for field in fields:
        stamp = row[field]
        if len(stamp) != 15 or not stamp[1:].isdecimal():
            raise ValueError(f"Invalid {field} stamp {stamp!r}")
        dates.append(datetime.strptime(stamp, "*%Y%m%d%H%M%S"))
    if dates != sorted(dates):
        raise ValueError(f"Unordered dates in {fields}")
    return dates


def daily_windows(row):
    """Read up to two same-day time windows, including times before 10 am.

    Args:
        row: Holiday schedule with paired start and end times.

    Returns:
        Pairs of civil times. An empty list means no daily restriction.

    Raises:
        ValueError: An endpoint is absent, invalid or precedes its start.
    """
    windows = []
    for index in (1, 2):
        pair = [row[f"TimeLimit{side}{index}"] for side in ("Start", "End")]
        if pair == ["-1", "-1"]:
            continue
        if not all(value.isdecimal() and len(value) <= 6 for value in pair):
            raise ValueError(f"Invalid daily time pair {pair}")
        start, end = (
            datetime.strptime(value.zfill(6), "%H%M%S").time() for value in pair
        )
        if start > end:
            raise ValueError(f"Unordered daily time pair {pair}")
        windows.append((start, end))
    return windows


def shadow_phase(row, at):
    """Locate a time among the instance, settlement and cleanup boundaries.

    Args:
        row: One DarkShadowOpen record.
        at: World clock reading, to the second.

    Returns:
        Diagnostic interval name, independent of the player's eligibility.
    """
    start, last_battle, reward, end, reset = ordered_dates(row, SHADOW_DATES)
    if at < start:
        return "before"
    if at <= last_battle:
        return "instance"
    if at < reward:
        return "between"
    if at <= end:
        return "rewards"
    return "ended" if at < reset else "cleared"


def inspect_events(root, at, level):
    """Separate static schedule conditions from live server and HUD state.

    Args:
        root: Mounted resource root with UpdateResPackage/ResData.
        at: Civil clock reading in the calendar's own time zone.
        level: Positive character level to compare with the table.

    Returns:
        Per-record observations and links missing from the mounted descriptions.

    Raises:
        ValueError: The input time or level is ambiguous, or the localized
            calendars are missing, malformed or disagree between languages.
    """
    if level < 1 or at.tzinfo is not None or at.microsecond:
        raise ValueError(
            "Provide a positive level and a world clock reading in whole seconds without an offset"
        )
    tabs = localized_rows(root, "HolidayTab", None, HOLIDAY_FIELDS)
    details = localized_rows(
        root,
        "HolidayTabDesc",
        None,
        ("LevelLimit", "GoBtnType", "QuicklyOpenUiID", "EntranceBtnType"),
    )
    flowers = localized_rows(
        root,
        "FestivalFlowerRankInfo",
        None,
        ("BeginTime", "EndTine", "IsOpen", "OpenLevel"),
    )
    shadows = localized_rows(
        root, "DarkShadowOpen", None, (*SHADOW_DATES, "RewardGroupId")
    )
    flags = localized_rows(
        root, "ActivityInfo", None, ("ShowInSeasonUI", "ShowPushBtn")
    )
    missing = {}
    holidays = {}
    for key, row in tabs.items():
        start, end = ordered_dates(row, ("DateLimitStart", "DateLimitEnd"))
        windows = daily_windows(row)
        link = int(row["DescId"])
        detail = details.get(link)
        if detail is None and link != -1:
            missing[key] = link
        holidays[key] = {
            "starts_at": start.isoformat(),
            "ends_at": end.isoformat(),
            "in_dates": start <= at <= end,
            "in_hours": not windows
            or any(begin <= at.time() <= stop for begin, stop in windows),
            "group_time": row["ActivityGroupTimeFlag"] == "1",
            "special_type": int(row["ActivitySpecialType"]),
            "entrance_id": int(row["EntranceId"]),
            "description_id": link,
            "minimum_level": int(detail["LevelLimit"]) if detail else None,
            "meets_level": level >= int(detail["LevelLimit"]) if detail else None,
            "go_button_type": int(detail["GoBtnType"]) if detail else None,
            "entrance_button_type": int(detail["EntranceBtnType"]) if detail else None,
            "ui_id": int(detail["QuicklyOpenUiID"]) if detail else None,
        }
    flower_ranks = {}
    for key, row in flowers.items():
        first, last = ordered_dates(row, ("BeginTime", "EndTine"))
        flower_ranks[key] = {
            "in_dates": first <= at <= last,
            "enabled": row["IsOpen"] == "1",
            "meets_level": level >= int(row["OpenLevel"]),
        }
    return {
        "at": at.isoformat(),
        "level": level,
        "holidays": holidays,
        "missing_descriptions": missing,
        "flower_ranks": flower_ranks,
        "dark_shadow": {
            key: {
                "phase": shadow_phase(row, at),
                "reward_group": int(row["RewardGroupId"]),
            }
            for key, row in shadows.items()
        },
        "activity_flags": {
            "season": sorted(
                key for key, row in flags.items() if row["ShowInSeasonUI"] == "1"
            ),
            "push": sorted(
                key for key, row in flags.items() if row["ShowPushBtn"] == "1"
            ),
        },
    }


def main():
    """Print independent event conditions for a specified world time and role."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--resource-root",
        required=True,
        type=Path,
        help="directory containing UpdateResPackage",
    )
    parser.add_argument(
        "--at",
        required=True,
        type=datetime.fromisoformat,
        help="world civil time, YYYY-MM-DDTHH:MM:SS",
    )
    parser.add_argument("--level", required=True, type=int, help="character level")
    args = parser.parse_args()
    try:
        report = inspect_events(args.resource_root, args.at, args.level)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
