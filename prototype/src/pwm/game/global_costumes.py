"""Authored body costumes for the local Global wardrobe."""

from pwm.protocol.catalog import single_values

EQUIP_COSTUME = 10631
COSTUME_EQUIPPED = 10540
DYE_COSTUME = 10640
TOGGLE_COSTUME_VISIBILITY = 11614
COSTUME_VISIBILITY = 13027
BODY_FASHION_PART = 2
CREATE_BODY_FASHION_VISUAL = 54
CREATE_BODY_FASHION_COLOR = 55
BROADCAST_BODY_VISUAL = 8
BROADCAST_BODY_FASHION_VISUAL = 42
BROADCAST_BODY_FASHION_COLOR = 43
CHARMING_YOUTH = 4
CHARMING_YOUTH_VISUAL = 131
BLACK_COLOR = 4
WHITE_COLOR = 0
BLACK_DYE_ITEM = 24535
WHITE_DYE_ITEM = 24500
CHARMING_YOUTH_DYE_COST = 8
CHARMING_YOUTH_BLACK_MAIN = BLACK_COLOR + 100
CHARMING_YOUTH_BLACK_WHITE = BLACK_COLOR + 100 * WHITE_COLOR
CHARMING_YOUTH_CHARM = 80
BLACK_DYE_CHARM = 4
WHITE_DYE_CHARM = 8
FASHION_COLOR_COUNT = 50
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
COSTUME_DYE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_costume_dye (
        character_id INTEGER NOT NULL,
        fashion_id INTEGER NOT NULL,
        color_index INTEGER NOT NULL,
        PRIMARY KEY (character_id, fashion_id),
        FOREIGN KEY (character_id, fashion_id) REFERENCES global_costumes (character_id, fashion_id) ON DELETE CASCADE
    )
"""


def costume_argument(payload, *, command=EQUIP_COSTUME, decoded=None):
    """Read the single positive ID used by wardrobe selection and visibility.

    Args:
        payload: Protobuf body containing a wardrobe ID or part.
        command: Equipment or visibility request.
        decoded: Optional request model from the dispatcher.

    Returns:
        The requested positive ID, or None for other forms.
    """
    fields = single_values(command, payload, decoded=decoded)
    if not fields or fields.keys() != {1}:
        return None
    fashion_id = fields[1]
    return fashion_id if 0 < fashion_id < 2**31 else None


def charming_youth_dye(payload, *, decoded=None):
    """Read one supported native Fixed Dye request for Charming Youth.

    Args:
        payload: Protobuf body carrying the costume, color and part flags.
        decoded: Optional request model from the dispatcher.

    Returns:
        The saved composite color and required items, or None for other requests.
    """
    fields = single_values(DYE_COSTUME, payload, decoded=decoded)
    if fields == {1: CHARMING_YOUTH, 2: BLACK_COLOR, 3: True, 4: False}:
        return CHARMING_YOUTH_BLACK_MAIN, (BLACK_DYE_ITEM,)
    if fields == {1: CHARMING_YOUTH, 2: CHARMING_YOUTH_BLACK_WHITE, 3: True, 4: True}:
        return CHARMING_YOUTH_BLACK_WHITE, (BLACK_DYE_ITEM, WHITE_DYE_ITEM)
    return None


def costume_entry(fashion_id, color=None):
    """Build a permanent wardrobe entry and any authored fixed dye.

    Args:
        fashion_id: Authored body costume ID.
        color: Saved composite color index, or None for the default appearance.

    Returns:
        Fields for the embedded Protobuf wardrobe entry.
    """
    body = {"f1": fashion_id, "f2": -1}
    if fashion_id == CHARMING_YOUTH or color is not None:
        selected = set() if color is None else {color % 100}
        if fashion_id == CHARMING_YOUTH and color == CHARMING_YOUTH_BLACK_WHITE:
            selected.add(WHITE_COLOR)
        body["f3"] = [index in selected for index in range(FASHION_COLOR_COUNT)]
    if color is not None:
        body["f4"] = color
    return body


def unlock_costume(database, role_id, fashion_id):
    """Add durable ownership in the caller's item use transaction.

    Args:
        database: Connection holding the inventory write transaction.
        role_id: Role using the costume item.
        fashion_id: Wardrobe ID granted by the catalog item.

    Returns:
        True when ownership was added, or False when the role already owns it.
    """
    return (
        database.execute(
            """
        INSERT INTO global_costumes (character_id, fashion_id) VALUES (?, ?)
        ON CONFLICT (character_id, fashion_id) DO NOTHING
    """,
            (role_id, fashion_id),
        ).rowcount
        == 1
    )


def equip_costume(database, role_id, fashion_id):
    """Select an owned costume for the current role.

    Args:
        database: Connection that commits the selection change.
        role_id: Authenticated role changing costumes.
        fashion_id: Requested wardrobe ID.

    Returns:
        The visibility of the selected costume, or None if the role lacks it.
    """
    equipped = (
        database.execute(
            """
        INSERT INTO global_costume_selection (character_id, fashion_id)
        SELECT character_id, fashion_id FROM global_costumes WHERE character_id = ? AND fashion_id = ?
        ON CONFLICT (character_id) DO UPDATE SET fashion_id = excluded.fashion_id
    """,
            (role_id, fashion_id),
        ).rowcount
        == 1
    )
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
    return database.execute("SELECT 1 FROM global_costume_hidden WHERE character_id = ?", (role_id,)).fetchone() is None


def costume_color(database, role_id, fashion_id):
    """Read the selected color for an owned costume.

    Args:
        database: Connection holding the wardrobe snapshot.
        role_id: Owner of the costume.
        fashion_id: Wardrobe ID of the costume.

    Returns:
        The saved color index, or None for the default appearance.
    """
    row = database.execute(
        "SELECT color_index FROM global_costume_dye WHERE character_id = ? AND fashion_id = ?", (role_id, fashion_id)
    ).fetchone()
    return row[0] if row is not None else None


def charming_youth_charm(database, role_id):
    """Read the permanent Charming Youth and Black dye charm for male Blademasters."""
    row = database.execute(
        """
        SELECT dye.color_index FROM global_costumes AS costume JOIN global_roles AS role USING (character_id)
        LEFT JOIN global_costume_dye AS dye USING (character_id, fashion_id)
        WHERE costume.character_id = ? AND costume.fashion_id = ? AND role.profession = 4 AND role.sex = 0
    """,
        (role_id, CHARMING_YOUTH),
    ).fetchone()
    if row is None:
        return 0
    color = row[0]
    if color == CHARMING_YOUTH_BLACK_WHITE:
        return CHARMING_YOUTH_CHARM + BLACK_DYE_CHARM + WHITE_DYE_CHARM
    return CHARMING_YOUTH_CHARM + BLACK_DYE_CHARM * (color == CHARMING_YOUTH_BLACK_MAIN)


def toggle_costume(database, role_id):
    """Flip visibility while keeping the equipped costume and its ownership.

    Args:
        database: Connection holding the wardrobe write transaction.
        role_id: Role whose selected costume visibility changes.

    Returns:
        The selected costume and its new visibility, or None without a selection.
    """
    selected = database.execute(
        "SELECT fashion_id FROM global_costume_selection WHERE character_id = ?", (role_id,)
    ).fetchone()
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
        Owned IDs with their saved colors, selected ID (-1 when unequipped), and selection visibility.
    """
    rows = database.execute(
        """
        SELECT costume.fashion_id, selection.fashion_id = costume.fashion_id,
               hidden.character_id IS NULL, dye.color_index
        FROM global_costumes AS costume LEFT JOIN global_costume_selection AS selection USING (character_id)
        LEFT JOIN global_costume_hidden AS hidden USING (character_id)
        LEFT JOIN global_costume_dye AS dye ON dye.character_id = costume.character_id
            AND dye.fashion_id = costume.fashion_id
        WHERE costume.character_id = ? ORDER BY costume.fashion_id
    """,
        (role_id,),
    ).fetchall()
    selected, shown = next(((fashion_id, bool(visible)) for fashion_id, worn, visible, _ in rows if worn), (-1, False))
    return {fashion_id: color for fashion_id, _, _, color in rows}, selected, shown
