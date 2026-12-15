"""Retain purchase deadlines across changes of stack or mail identity."""

from sqlite3 import IntegrityError


SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_resale_deadlines (
        kind TEXT NOT NULL CHECK (kind IN ('mail', 'stack')),
        guid INTEGER NOT NULL,
        available_at INTEGER NOT NULL,
        PRIMARY KEY (kind, guid)
    )
"""


def deadline(database, guid, *, kind="stack"):
    """Read the deadline for a named object, including in profiles without a market."""
    if not database.execute("SELECT 1 FROM sqlite_schema WHERE name = 'global_resale_deadlines'").fetchone():
        return 0
    row = database.execute("""
        SELECT available_at FROM global_resale_deadlines WHERE kind = ? AND guid = ?
    """, (kind, guid)).fetchone()
    return row[0] if row else 0


def restrict(database, guid, available_at, *, kind="stack"):
    """Retain the latest restriction when quantities are combined."""
    if not available_at:
        return
    saved = database.execute("""
        INSERT INTO global_resale_deadlines (kind, guid, available_at) VALUES (?, ?, ?)
        ON CONFLICT(kind, guid) DO UPDATE SET available_at = MAX(available_at, excluded.available_at)
    """, (kind, guid, available_at))
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the resale deadline")
