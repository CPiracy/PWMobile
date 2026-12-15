"""Shared reset boundary for world quotas without a profile-specific calendar."""


DAY_START_HOUR = 4
UTC_OFFSET_MINUTES = 0
DAY_SECONDS = 86400


def world_day(now, *, hour_utc=None):
    """Return the quota day number for an epoch timestamp in seconds."""
    if hour_utc is not None:
        return int((now - hour_utc * 3600) // DAY_SECONDS)
    return int((now + UTC_OFFSET_MINUTES * 60 - DAY_START_HOUR * 3600) // DAY_SECONDS)


def next_world_reset(now):
    """Return the first world day boundary strictly after the supplied timestamp."""
    return (world_day(now) + 1) * DAY_SECONDS + DAY_START_HOUR * 3600 - UTC_OFFSET_MINUTES * 60


def reset_hour_override(profile):
    """Read an explicit UTC reset hour for calendars independent of world time."""
    if "day_start_hour_utc" not in profile:
        return None
    hour = profile["day_start_hour_utc"]
    if type(hour) is not int or not 0 <= hour < 24:
        raise ValueError("Invalid UTC reset hour")
    return hour
