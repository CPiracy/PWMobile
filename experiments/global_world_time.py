"""Shared reset boundary for world quotas without a profile-specific calendar."""


DAY_START_HOUR_UTC = 4
DAY_SECONDS = 86400


def world_day(now):
    """Return the quota day number for an epoch timestamp in seconds."""
    return int((now - DAY_START_HOUR_UTC * 3600) // DAY_SECONDS)
