"""Read-only Global Homestead Tribe map for a freshly initialized world."""

from global_wire import blob, integer, scalar_fields


REGION_HOME_COUNTS_REQUEST = 11795
REGION_HOME_COUNTS = 12766
REGION_CHANNELS_REQUEST = 11162
REGION_CHANNELS = 11847
CHANNEL_MAP_REQUEST = 10051
CHANNEL_MAP = 11251
FREE_SETTLEMENT = 12640
OPEN_HOME_FIELD = 824
OPEN_HOME_LEVEL_FIELD = 825
OPEN_HOME_LEVEL = 79
REGION_COUNT = 12
NO_HOME_GUID = 2**64 - 1
MAP_REQUESTS = (REGION_HOME_COUNTS_REQUEST, REGION_CHANNELS_REQUEST, CHANNEL_MAP_REQUEST)


def empty_map_reply(message, payload):
    if message == REGION_HOME_COUNTS_REQUEST:
        return (REGION_HOME_COUNTS, integer(1, 0) * REGION_COUNT) if not payload else None
    try:
        fields = tuple(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    region = values.get(1)
    if region not in range(REGION_COUNT):
        return None
    if message == REGION_CHANNELS_REQUEST and len(fields) == 1:
        return REGION_CHANNELS, (integer(1, region) + integer(2, 0) + blob(3, b"")
                                 + integer(4, 0) + integer(5, 0) + blob(6, b""))
    if message == CHANNEL_MAP_REQUEST and len(fields) == 2 and values.get(2) == 0:
        return CHANNEL_MAP, integer(1, region) + integer(2, 0) + integer(6, NO_HOME_GUID)
    return None
