"""Persist the active preset of the local Fate Chart profile."""

from global_wire import integer, scalar_fields


OPEN_FATE_CHART = 2135
SELECT_PRESET = 12723
SYNC_FATE = 10525
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_fate_presets (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles(character_id) ON DELETE CASCADE,
        preset_id INTEGER NOT NULL CHECK (preset_id BETWEEN 0 AND 2)
    )
"""


def requested_preset(payload):
    """Decode the selected preset after checking the three client slot indices.

    Args:
        payload: Encoded body of the preset selection request.

    Returns:
        The selected index, or None for a malformed or unknown selection.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0}))
    except (IndexError, ValueError):
        return None
    if len(fields) == 1 and fields[0][1] in range(3):
        return fields[0][1]
    return None


def snapshot(database, role_id, *, selected=None):
    """Read the authoritative preset after an optional selection.

    This profile has no Fate Chip or cultivation stage. The client refresh
    consumes these values together with the active index.

    Args:
        database: World database in the caller's transaction.
        role_id: Selected character that owns the preset.
        selected: New preset index, or None for a read-only snapshot.

    Returns:
        The encoded Fate Chart snapshot.

    Raises:
        sqlite3.Error: SQLite could not record or read the state.
    """
    if selected is not None:
        database.execute("""
            INSERT INTO global_fate_presets (character_id, preset_id) VALUES (?, ?)
            ON CONFLICT(character_id) DO UPDATE SET preset_id = excluded.preset_id
            WHERE preset_id <> excluded.preset_id
        """, (role_id, selected))
    row = database.execute("SELECT preset_id FROM global_fate_presets WHERE character_id = ?", (role_id,)).fetchone()
    return integer(1, 0) + integer(2, 0) + integer(3, 0) + integer(5, 0 if row is None else row[0])
