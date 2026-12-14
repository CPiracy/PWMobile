"""Select quest-earned companions independently of ordinary pet slots."""

from global_missions import mission_is_turned_in
from global_wire import integer, scalar_fields


SELECT = 10365
SYNC = 11999
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_eidolon_selection (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles(character_id) ON DELETE CASCADE,
        guid TEXT NOT NULL,
        mission_id INTEGER NOT NULL
    )
"""


def parse(profile, missions):
    """Validate a map from unsigned decimal companion IDs to required quests.

    Args:
        profile: Nonempty JSON object keyed by canonical GUID strings.
        missions: Configured mission definitions indexed by ID.

    Returns:
        A map keyed by Python integers, excluding the no-selection sentinel.

    Raises:
        ValueError: If an ID or a quest reference is invalid.
    """
    if not isinstance(profile, dict) or not profile:
        raise ValueError("Expected a nonempty companion mission map")
    result = {}
    for key, mission in profile.items():
        if (not isinstance(key, str) or not key.isascii() or not key.isdecimal() or key.startswith("0")
                or len(key) > 20 or int(key) >= 2**64 - 1 or type(mission) is not int or mission not in missions):
            raise ValueError("Expected a valid companion GUID and a configured mission")
        result[int(key)] = mission
    return result


def selection(database, role_id, missions, payload=None):
    """Restore or select a companion whose quest this role has turned in.

    The caller holds a transaction. SQLite uses signed integers, so the saved
    GUID uses decimal text. Both IDs must still match after a profile change.

    Args:
        database: World connection.
        role_id: Current role.
        missions: Validated GUID to quest mapping.
        payload: Single GUID field, or None to restore the previous selection.

    Returns:
        Active GUID sync body, or None if no valid selection exists.
    """
    if payload is None:
        row = database.execute(
            "SELECT guid, mission_id FROM global_eidolon_selection WHERE character_id = ?", (role_id,)
        ).fetchone()
        if row is None:
            return None
        guid, mission = int(row[0]), row[1]
        if missions.get(guid) != mission:
            return None
    else:
        try:
            fields = list(scalar_fields(payload, wire_types={1: 0}))
        except (ValueError, IndexError):
            return None
        if len(fields) != 1:
            return None
        guid = fields[0][1]
        mission = missions.get(guid)
    if mission is None or not mission_is_turned_in(database, role_id, mission):
        return None
    if payload is not None:
        database.execute("""
            INSERT INTO global_eidolon_selection (character_id, guid, mission_id) VALUES (?, ?, ?)
            ON CONFLICT(character_id) DO UPDATE SET guid = excluded.guid, mission_id = excluded.mission_id
        """, (role_id, str(guid), mission))
    return integer(1, 0) + integer(2, guid)
