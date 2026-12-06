"""Permanent system titles awarded by Global missions."""

from global_wire import integer


SYNC_TITLE_INFO = 11489
UPDATE_TITLE = 12951
BROADCAST_CURRENT_TITLE = 10574

TITLE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_role_titles (
        acquisition_id INTEGER PRIMARY KEY,
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        title_id INTEGER NOT NULL CHECK (title_id > 0),
        acquired_at INTEGER NOT NULL CHECK (acquired_at > 0),
        UNIQUE (character_id, title_id)
    )
"""


def award_title(database, role_id, title_id, acquired_at):
    return bool(database.execute("""
        INSERT INTO global_role_titles (character_id, title_id, acquired_at) VALUES (?, ?, ?)
        ON CONFLICT (character_id, title_id) DO NOTHING
    """, (role_id, title_id, acquired_at)).rowcount)


def title_update(title_id, acquired_at):
    return integer(1, 0) + integer(3, title_id) + integer(4, acquired_at) + integer(5, 1) + integer(8, 0)


def current_title(role_id, title_id):
    return integer(1, role_id) + integer(2, title_id)


def load_titles(database, role_id):
    return database.execute("""
        SELECT title_id, acquired_at FROM global_role_titles
        WHERE character_id = ? ORDER BY acquisition_id
    """, (role_id,)).fetchall()


def title_info(titles):
    fields = b"".join(integer(1, title_id) for title_id, _ in titles)
    fields += b"".join(integer(2, acquired_at) for _, acquired_at in titles)
    if titles:
        fields += integer(7, titles[-1][0])
    return fields + integer(8, 0) + integer(9, 0) * len(titles)
