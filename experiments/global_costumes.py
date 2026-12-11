"""Authored body costumes for the local Global wardrobe."""

from global_wire import integer, scalar_fields


EQUIP_COSTUME = 10631
COSTUME_EQUIPPED = 10540
TOGGLE_COSTUME_VISIBILITY = 11614
COSTUME_VISIBILITY = 13027
BODY_FASHION_PART = 2
CREATE_BODY_FASHION_VISUAL = 54
BROADCAST_BODY_FASHION_VISUAL = 42
COSTUME_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_costumes (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        fashion_id INTEGER NOT NULL,
        PRIMARY KEY (character_id, fashion_id)
    )
"""
COSTUME_SELECTION_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_costume_selection (
        character_id INTEGER PRIMARY KEY,
        fashion_id INTEGER NOT NULL,
        FOREIGN KEY (character_id, fashion_id) REFERENCES global_costumes (character_id, fashion_id) ON DELETE CASCADE
    )
"""
COSTUME_HIDDEN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_costume_hidden (
        character_id INTEGER PRIMARY KEY REFERENCES global_costume_selection (character_id) ON DELETE CASCADE
    )
"""


def costume_argument(payload):
    """Read the single positive ID used by wardrobe selection and visibility.

    Args:
        payload: Protobuf body containing a wardrobe ID or part.

    Returns:
        The requested positive ID, or None for other forms.
    """
    try:
        (_, fashion_id), = scalar_fields(payload, wire_types={1: 0})
    except (IndexError, ValueError):
        return None
    return fashion_id if 0 < fashion_id < 2**31 else None


def costume_entry(fashion_id):
    """Encode a permanent wardrobe entry with its default appearance.

    Args:
        fashion_id: Authored body costume ID.

    Returns:
        Encoded costume ownership entry.
    """
    return integer(1, fashion_id) + integer(2, -1)


def unlock_costume(database, role_id, fashion_id):
    """Add durable ownership in the caller's item use transaction.

    Args:
        database: Connection holding the inventory write transaction.
        role_id: Role using the costume item.
        fashion_id: Wardrobe ID granted by the catalog item.

    Returns:
        True when ownership was added, or False when the role already owns it.
    """
    return database.execute("""
        INSERT INTO global_costumes (character_id, fashion_id) VALUES (?, ?)
        ON CONFLICT (character_id, fashion_id) DO NOTHING
    """, (role_id, fashion_id)).rowcount == 1


def equip_costume(database, role_id, fashion_id):
    """Select an owned costume for the current role.

    Args:
        database: Connection that commits the selection change.
        role_id: Authenticated role changing costumes.
        fashion_id: Requested wardrobe ID.

    Returns:
        The visibility of the selected costume, or None if the role lacks it.
    """
    equipped = database.execute("""
        INSERT INTO global_costume_selection (character_id, fashion_id)
        SELECT character_id, fashion_id FROM global_costumes WHERE character_id = ? AND fashion_id = ?
        ON CONFLICT (character_id) DO UPDATE SET fashion_id = excluded.fashion_id
    """, (role_id, fashion_id)).rowcount == 1
    return costume_shown(database, role_id) if equipped else None


def costume_shown(database, role_id):
    """Read whether visibility is enabled for a role with a selected costume.

    The absence of an override preserves the visible selection of existing saves.

    Args:
        database: Connection holding the wardrobe transaction.
        role_id: Role with a selected body costume.

    Returns:
        Whether to show the selected costume.
    """
    return database.execute("SELECT 1 FROM global_costume_hidden WHERE character_id = ?",
                            (role_id,)).fetchone() is None


def toggle_costume(database, role_id):
    """Flip visibility while keeping the equipped costume and its ownership.

    Args:
        database: Connection holding the wardrobe write transaction.
        role_id: Role whose selected costume visibility changes.

    Returns:
        The selected costume and its new visibility, or None without a selection.
    """
    selected = database.execute("SELECT fashion_id FROM global_costume_selection WHERE character_id = ?",
                                (role_id,)).fetchone()
    if selected is None:
        return None
    shown = not costume_shown(database, role_id)
    if shown:
        database.execute("DELETE FROM global_costume_hidden WHERE character_id = ?", (role_id,))
    else:
        database.execute("INSERT INTO global_costume_hidden (character_id) VALUES (?)", (role_id,))
    return selected[0], shown


def load_costumes(database, role_id):
    """Read the costume collection and selection from the same snapshot.

    Args:
        database: Connection used to read the wardrobe.
        role_id: Role whose wardrobe is being synchronized.

    Returns:
        The owned IDs, selected ID (-1 when unequipped), and selection visibility.
    """
    rows = database.execute("""
        SELECT costume.fashion_id, selection.fashion_id = costume.fashion_id, hidden.character_id IS NULL
        FROM global_costumes AS costume LEFT JOIN global_costume_selection AS selection USING (character_id)
        LEFT JOIN global_costume_hidden AS hidden USING (character_id)
        WHERE costume.character_id = ? ORDER BY costume.fashion_id
    """, (role_id,)).fetchall()
    selected, shown = next(((fashion_id, bool(visible)) for fashion_id, worn, visible in rows if worn), (-1, False))
    return [fashion_id for fashion_id, _, _ in rows], selected, shown
