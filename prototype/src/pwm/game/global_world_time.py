"""Shared reset boundary for world quotas without a profile-specific calendar."""

from contextlib import contextmanager
from contextvars import ContextVar

DAY_START_HOUR = 4
UTC_OFFSET_MINUTES = 0
DAY_SECONDS = 86400


_calendar = ContextVar("world_calendar", default=(None, 1))


@contextmanager
def calendar(game):
    """Apply one world's daily and weekly boundaries to the current worker.

    Args:
        game: Validated gameplay settings.

    Yields:
        The scope in which the world's calendar applies.
    """
    seconds = None
    if game.day_start is not None:
        hour, minute = map(int, game.day_start.split(":"))
        seconds = hour * 3600 + minute * 60
    token = _calendar.set((seconds, game.week_start or 1))
    try:
        yield
    finally:
        _calendar.reset(token)


def day_offset(*, default_hour=None, offset_minutes=None):
    """Find the reset offset relative to UTC midnight.

    Args:
        default_hour: Original hour for features with a different default.
        offset_minutes: World time zone of a profile with its own offset.

    Returns:
        Signed seconds from midnight.
    """
    seconds, _ = _calendar.get()
    if seconds is None:
        seconds = (DAY_START_HOUR if default_hour is None else default_hour) * 3600
    return seconds - (UTC_OFFSET_MINUTES if offset_minutes is None else offset_minutes) * 60


def world_week_start(now, *, date_key=False):
    """Find the weekly quota boundary for the active world.

    Args:
        now: Unix timestamp in seconds.
        date_key: Keep the shop's midnight date key and its original daily reset.
            Other weekly quotas historically reset at midnight.

    Returns:
        Week start in Unix seconds, or its date at midnight for shop keys.
    """
    _, weekday = _calendar.get()
    offset = day_offset(default_hour=None if date_key else 0)
    day = int((now - offset) // DAY_SECONDS)
    start = day - (day + 4 - weekday) % 7
    return start * DAY_SECONDS + (0 if date_key else offset)


def world_day(now, *, hour_utc=None, offset_minutes=None):
    """Return the quota day number for an epoch timestamp.

    Args:
        now: Unix timestamp in seconds.
        hour_utc: Independent profile calendar when specified.
        offset_minutes: Optional world time zone override.

    Returns:
        Number of elapsed game days since the epoch.
    """
    if hour_utc is not None:
        return int((now - hour_utc * 3600) // DAY_SECONDS)
    return int((now - day_offset(offset_minutes=offset_minutes)) // DAY_SECONDS)


def next_world_reset(now):
    """Find the next world day boundary.

    Args:
        now: Unix timestamp in seconds.

    Returns:
        First reset strictly after the supplied time.
    """
    return (world_day(now) + 1) * DAY_SECONDS + day_offset()


def reset_hour_override(profile):
    """Read an explicit UTC reset hour for calendars independent of world time."""
    if "day_start_hour_utc" not in profile:
        return None
    hour = profile["day_start_hour_utc"]
    if type(hour) is not int or not 0 <= hour < 24:
        raise ValueError("Invalid UTC reset hour")
    return hour
