"""Test season calendar diagnostics with small synthetic resource overlays."""

from datetime import datetime

import pytest
from inspect_season_events import inspect_events


@pytest.fixture
def calendar(tmp_path):
    """Build a schedule with two daily windows and a second stage for rewards.

    Args:
        tmp_path: Isolated test directory.

    Returns:
        Resource root containing one language.
    """
    folder = tmp_path / "UpdateResPackage/ResData/EN/Table"
    folder.mkdir(parents=True)
    tables = {
        "HolidayTab": (
            "Id ActivitySpecialType ActivityGroupTimeFlag EntranceId DateLimitStart DateLimitEnd "
            "TimeLimitStart1 TimeLimitEnd1 TimeLimitStart2 TimeLimitEnd2 DescId",
            "INT INT INT INT INT64 INT64 INT INT INT INT INT",
            "#metadata",
            "1 -1 -1 -1 *20260101040000 *20260103235959 40000 120000 190000 200000 90",
            "2 6 -1 -1 *20260101040000 *20260103235959 -1 -1 -1 -1 91",
            "3 -1 1 -1 *20260101040000 *20260103235959 -1 -1 -1 -1 -1",
        ),
        "HolidayTabDesc": ("Id LevelLimit GoBtnType QuicklyOpenUiID EntranceBtnType", "90 20 2 123 0"),
        "FestivalFlowerRankInfo": (
            "Id BeginTime EndTine IsOpen OpenLevel",
            "4 *20260101040000 *20260103235959 1 29",
            "5 *20260101040000 *20260103235959 0 1",
        ),
        "DarkShadowOpen": (
            "Id StartDate CopySceneEndDate RewardDate EndDate ClearRankDate RewardGroupId",
            "7 *20260101040000 *20260102035959 *20260102040500 *20260103035500 *20260103040000 8",
        ),
        "ActivityInfo": ("Id ShowInSeasonUI ShowPushBtn", "101 1 0", "102 0 1"),
    }
    for table, rows in tables.items():
        (folder / f"{table}_JD.txt").write_text("\n".join(rows).replace(" ", "\t"), encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("instant", "level", "expected"),
    [
        ("2026-01-01T03:59:59", 20, (False, False, True)),
        ("2026-01-01T04:00:00", 19, (True, True, False)),
        ("2026-01-02T12:00:00", 20, (True, True, True)),
        ("2026-01-02T12:00:01", 20, (True, False, True)),
        ("2026-01-02T19:00:00", 20, (True, True, True)),
        ("2026-01-04T04:00:00", 20, (False, True, True)),
    ],
)
def test_holiday_conditions_are_independent(calendar, instant, level, expected):
    """Keep the date, daily opening and role level distinct from HUD behavior.

    Args:
        calendar: Synthetic overlay root.
        instant: World civil time to inspect.
        level: Current character level.
        expected: Independent calendar, time of day and level checks.
    """
    result = inspect_events(calendar, datetime.fromisoformat(instant), level)
    event = result["holidays"][1]
    assert (event["in_dates"], event["in_hours"], event["meets_level"]) == expected
    assert event["ui_id"] == 123
    assert result["missing_descriptions"] == {2: 91}
    assert result["holidays"][2]["meets_level"] is None
    assert result["holidays"][3]["group_time"] is True
    assert result["holidays"][3]["meets_level"] is None
    assert result["activity_flags"] == {"season": [101], "push": [102]}


@pytest.mark.parametrize(
    ("instant", "phase"),
    [
        ("2025-12-31T23:59:59", "before"),
        ("2026-01-02T03:59:59", "instance"),
        ("2026-01-02T04:00:00", "between"),
        ("2026-01-02T04:05:00", "rewards"),
        ("2026-01-03T03:55:01", "ended"),
        ("2026-01-03T04:00:00", "cleared"),
    ],
)
def test_calendar_types_have_independent_phases(calendar, instant, phase):
    """Check that the instance, its rewards and the ranking reset are distinct.

    Args:
        calendar: Synthetic overlay root.
        instant: World civil time to inspect.
        phase: Expected interval in the staged activity.
    """
    result = inspect_events(calendar, datetime.fromisoformat(instant), 28)
    assert result["dark_shadow"][7]["phase"] == phase
    assert not result["flower_ranks"][4]["meets_level"]
    assert result["flower_ranks"][4]["enabled"]
    assert not result["flower_ranks"][5]["enabled"]


@pytest.mark.parametrize(
    ("old", "new"),
    [("120000", "-1"), ("120000", "126000"), ("*20260103235959", "*20250103235959")],
)
def test_ambiguous_window_is_not_treated_as_open(calendar, old, new):
    """Reject missing daily endpoints, invalid clock values and reversed dates.

    Args:
        calendar: Synthetic overlay root.
        old: Original cell.
        new: Corrupt replacement.
    """
    path = calendar / "UpdateResPackage/ResData/EN/Table/HolidayTab_JD.txt"
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    with pytest.raises(ValueError):
        inspect_events(calendar, datetime(2026, 1, 2), 20)
