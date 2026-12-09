"""Authored body costumes for the local Global wardrobe."""

from global_wire import integer, scalar_fields


EQUIP_COSTUME = 10631
COSTUME_EQUIPPED = 10540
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


def costume_equip_argument(payload):
    """Read the ordinary equip request that only carries a wardrobe ID.

    Args:
        payload: Protobuf body of the equip request.

    Returns:
        The requested positive wardrobe ID, or None for other forms.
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
        True if the requested costume belongs to the role.
    """
    return database.execute("""
        INSERT INTO global_costume_selection (character_id, fashion_id)
        SELECT character_id, fashion_id FROM global_costumes WHERE character_id = ? AND fashion_id = ?
        ON CONFLICT (character_id) DO UPDATE SET fashion_id = excluded.fashion_id
    """, (role_id, fashion_id)).rowcount == 1


def load_costumes(database, role_id):
    """Read the costume collection and selection from the same snapshot.

    Args:
        database: Connection used to read the wardrobe.
        role_id: Role whose wardrobe is being synchronized.

    Returns:
        The owned wardrobe IDs and the selected ID, or -1 when unequipped.
    """
    rows = database.execute("""
        SELECT costume.fashion_id, selection.fashion_id = costume.fashion_id
        FROM global_costumes AS costume LEFT JOIN global_costume_selection AS selection USING (character_id)
        WHERE costume.character_id = ? ORDER BY costume.fashion_id
    """, (role_id,)).fetchall()
    return [fashion_id for fashion_id, _ in rows], next((fashion_id for fashion_id, worn in rows if worn), -1)
