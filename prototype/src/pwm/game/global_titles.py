"""Earned titles and a role's saved display choice."""

from sqlite3 import IntegrityError

from pwm.game.local_rules import require
from pwm.protocol.catalog import command_type, single_values

SYNC_TITLE_INFO = 11489
UPDATE_TITLE = 12951
BROADCAST_CURRENT_TITLE = 10574
EQUIP_TITLE = 11173
UNEQUIP_TITLE = 11849

TITLE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_role_titles (
        acquisition_id INTEGER PRIMARY KEY,
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        title_id INTEGER NOT NULL CHECK (title_id > 0),
        acquired_at INTEGER NOT NULL CHECK (acquired_at > 0),
        UNIQUE (character_id, title_id)
    )
"""
TITLE_SELECTION_SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_title_selection (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        title_id INTEGER NOT NULL CHECK (title_id >= 0)
    )
"""


def parse_title_luck_bonuses(profile, maximum):
    """Parse an optional mapping of authored title IDs to luck bonuses.

    Args:
        profile: JSON object with decimal title IDs and positive integer bonuses.
        maximum: Inclusive bound on IDs and bonuses.

    Returns:
        Bonuses indexed by integer title ID.

    Raises:
        ValueError: The profile contains an invalid title ID or bonus.
    """
    if profile is None:
        return {}
    if not isinstance(profile, dict):
        raise ValueError("Title luck bonuses require a JSON object")
    bonuses = {}
    for key, bonus in profile.items():
        if (
            not isinstance(key, str)
            or not key.isascii()
            or not key.isdecimal()
            or key.startswith("0")
            or len(key) > 10
            or int(key) > maximum
            or type(bonus) is not int
            or not 1 <= bonus <= maximum
        ):
            raise ValueError("Invalid title ID or luck bonus")
        bonuses[int(key)] = bonus
    return bonuses


def award_title(database, role_id, title_id, acquired_at):
    return bool(
        database.execute(
            """
        INSERT INTO global_role_titles (character_id, title_id, acquired_at) VALUES (?, ?, ?)
        ON CONFLICT (character_id, title_id) DO NOTHING
    """,
            (role_id, title_id, acquired_at),
        ).rowcount
    )


def title_update(title_id, acquired_at):
    return command_type(UPDATE_TITLE)(f1=0, f3=title_id, f4=acquired_at, f5=1, f8=0).SerializeToString()


def current_title(role_id, title_id):
    return command_type(BROADCAST_CURRENT_TITLE)(f1=role_id, f2=title_id).SerializeToString()


def load_titles(database, role_id):
    return database.execute(
        """
        SELECT title_id, acquired_at FROM global_role_titles
        WHERE character_id = ? ORDER BY acquisition_id
    """,
        (role_id,),
    ).fetchall()


def selected_title(database, role_id, titles=()):
    """Resolve the saved display choice or use the latest earned title.

    An explicit zero hides titles. Saves with no selection retain the
    default of wearing their most recently earned title.

    Args:
        database: Connection containing title and selection records.
        role_id: Owner whose title to display.
        titles: Earned titles in acquisition order, if loaded by the caller.

    Returns:
        The visible title ID, zero for an explicit hide, or None if absent.
    """
    row = database.execute("SELECT title_id FROM lab_title_selection WHERE character_id = ?", (role_id,)).fetchone()
    if row is not None:
        return row[0]
    return titles[-1][0] if titles else None


def title_choice_request(message, payload, *, decoded=None):
    """Read a native request to select or hide a displayed title.

    Args:
        message: Equip or unequip request ID.
        payload: Unmasked request body.
        decoded: Optional request model from the dispatcher.

    Returns:
        The choice accepted by the shared title operation, or None for malformed input.
    """
    if message == UNEQUIP_TITLE:
        return {"title_id": None} if not payload else None
    fields = single_values(message, payload, decoded=decoded)
    if fields and fields.keys() == {1} and fields[1] > 0:
        return {"title_id": fields[1]}
    return None


def title_state(database, account_id, role_id, body):
    """Read owned titles and apply an optional display choice.

    Keep the choice separate from the earned set so hiding a title or
    wearing an earlier title never removes a reward.

    Args:
        database: Database connection within the caller's transaction.
        account_id: Account in the authenticated session.
        role_id: Role whose titles are being read or selected.
        body: Display selection containing an earned ID or null, if present.

    Returns:
        Owned titles and the active title for the API, plus whether it changed.

    Raises:
        RuleError: The role, selection or title cannot be used.
        IntegrityError: The display choice could not be saved.
    """
    owned = database.execute(
        """
        SELECT 1 FROM characters JOIN global_roles ON global_roles.character_id = characters.id
        WHERE characters.id = ? AND account_id = ?
    """,
        (role_id, account_id),
    ).fetchone()
    require(owned is not None, "character_not_found", 404)
    titles = load_titles(database, role_id)
    old_title = selected_title(database, role_id, titles)
    if body is None:
        return {"active_title": old_title or None, "titles": [dict(row) for row in titles]}, False
    title_id = body.get("title_id")
    require(
        body.keys() == {"title_id"} and (title_id is None or (type(title_id) is int and title_id > 0)),
        "invalid_title_selection",
        400,
    )
    require(title_id is None or any(row["title_id"] == title_id for row in titles), "title_not_owned")
    saved = database.execute(
        """
        INSERT INTO lab_title_selection (character_id, title_id) VALUES (?, ?)
        ON CONFLICT (character_id) DO UPDATE SET title_id = excluded.title_id
    """,
        (role_id, title_id or 0),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save title selection")
    return {"active_title": title_id, "titles": [dict(row) for row in titles]}, (old_title or None) != title_id


def title_info(titles, title_id=None):
    """Encode the earned titles and current display selection.

    An explicit zero remains in the message so a role can hide an earned
    title. Omitting the selection retains the most recent title default.

    Args:
        titles: Earned titles in acquisition order.
        title_id: Current ID, zero to hide, or None to use the default.

    Returns:
        Encoded title information for the local game connection.
    """
    if title_id is None and titles:
        title_id = titles[-1][0]
    return command_type(SYNC_TITLE_INFO)(
        f1=[earned for earned, _ in titles],
        f2=[acquired for _, acquired in titles],
        f7=title_id,
        f8=0,
        f9=[0] * len(titles),
    ).SerializeToString()
