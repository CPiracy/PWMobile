"""Empty Homestead Tribe map and private homes for the authored TCP profile."""

from global_wire import blob, integer, scalar_fields
from local_campaign import load
from local_rules import RuleError


REGION_HOME_COUNTS_REQUEST = 11795
REGION_HOME_COUNTS = 12766
REGION_CHANNELS_REQUEST = 11162
REGION_CHANNELS = 11847
CHANNEL_MAP_REQUEST = 10051
CHANNEL_MAP = 11251
FREE_SETTLEMENT = 12640
SYNC_HOME_DATA = 12510
ENTER_HOME = 11866
SELF_HOME_TYPE = 1
OPEN_HOME_FIELD = 824
OPEN_HOME_LEVEL_FIELD = 825
OPEN_HOME_LEVEL = 79
REGION_COUNT = 12
NO_HOME_GUID = 2**64 - 1
MAP_REQUESTS = (REGION_HOME_COUNTS_REQUEST, REGION_CHANNELS_REQUEST, CHANNEL_MAP_REQUEST)
PERSONAL_HOME_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_personal_homes (
        home_guid INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id INTEGER NOT NULL UNIQUE REFERENCES global_roles (character_id) ON DELETE CASCADE
    )
"""


def personal_home(database, role_id):
    """Find the permanent home GUID for the selected role.

    Args:
        database: Open local world connection.
        role_id: Character GUID.

    Returns:
        Assigned home GUID or None before assignment.
    """
    row = database.execute("SELECT home_guid FROM global_personal_homes WHERE character_id = ?", (role_id,)).fetchone()
    return row[0] if row is not None else None


def personal_home_owner(database, home_guid):
    """Find the owner of the requested authored home.

    Args:
        database: Open local world connection.
        home_guid: Unsigned client identifier for the home.

    Returns:
        Character ID of the owner or None for an unassigned home GUID.
    """
    if home_guid > 2**63 - 1:
        return None
    row = database.execute("SELECT character_id FROM global_personal_homes WHERE home_guid = ?", (home_guid,)).fetchone()
    return row[0] if row is not None else None


def can_visit_home(database, owner_id, role_id, now):
    """Check admission using the owner's authored plot permission.

    Args:
        database: Open local world connection.
        owner_id: Character ID of the assigned home owner.
        role_id: Character requesting entry.
        now: Current time in Unix seconds for restoring the owner's campaign.

    Returns:
        Whether the role owns the home or has an active plot grant.
    """
    if role_id == owner_id:
        return True
    try:
        load(database, owner_id, now).plot_view(owner_id, role_id)
    except RuleError:
        return False
    return True


def prepare_personal_home(database, role_id, *, eligible):
    """Give an eligible role one persistent home assignment.

    An existing assignment is returned even if the role's current level
    falls below the threshold for new assignments.

    Args:
        database: Open autocommit connection to the local world.
        role_id: Selected character eligible to receive a home.
        eligible: Whether this role meets the authored assignment rule.

    Returns:
        Home GUID or None if the role has yet to qualify.
    """
    guid = personal_home(database, role_id)
    if guid is None and eligible:
        database.execute("""
            INSERT INTO global_personal_homes (character_id) VALUES (?) ON CONFLICT (character_id) DO NOTHING
        """, (role_id,))
        guid = personal_home(database, role_id)
    return guid


def personal_home_message(home_guid, role_id):
    """Encode the selected role's self-home binding.

    Args:
        home_guid: Stable identifier assigned to the personal home.
        role_id: Character GUID of the master.

    Returns:
        Encoded self-home synchronization payload.
    """
    return integer(1, SELF_HOME_TYPE) + integer(2, home_guid) + integer(3, role_id)


def requested_home(payload):
    """Read the home GUID from a single-field entry request.

    Args:
        payload: Protobuf body of the entry request.

    Returns:
        Requested GUID or None if the request is malformed.
    """
    try:
        (_, guid), = scalar_fields(payload, wire_types={1: 0})
    except (IndexError, ValueError):
        return None
    return guid if 0 < guid < NO_HOME_GUID else None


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
