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


def allow_relisting(database, lots, sales):
    """Remove lifetime uniqueness of source item IDs while retaining completed sales."""
    original = database.execute("SELECT sql FROM sqlite_schema WHERE type = 'table' AND name = ?", (lots,)).fetchone()
    if not original or "source_guid INTEGER NOT NULL UNIQUE" not in original[0]:
        return
    database.execute("SAVEPOINT allow_relisting")
    try:
        schema = database.execute(
            """
            SELECT sql FROM sqlite_schema WHERE type = 'table' AND name = ?
        """,
            (sales,),
        ).fetchone()[0]
        extras = database.execute(
            """
            SELECT sql FROM sqlite_schema
            WHERE tbl_name IN (?, ?) AND type IN ('index', 'trigger') AND sql IS NOT NULL
        """,
            (lots, sales),
        ).fetchall()
        sequences = database.execute(
            "SELECT name, seq FROM sqlite_sequence WHERE name IN (?, ?)", (lots, sales)
        ).fetchall()
        database.execute(f"CREATE TEMP TABLE saved_sales AS SELECT * FROM {sales}")
        database.execute(f"CREATE TEMP TABLE saved_lots AS SELECT * FROM {lots}")
        database.execute(f"DROP TABLE {sales}")
        database.execute(f"DROP TABLE {lots}")
        database.execute(original[0].replace("source_guid INTEGER NOT NULL UNIQUE", "source_guid INTEGER NOT NULL"))
        database.execute(f"INSERT INTO {lots} SELECT * FROM temp.saved_lots")
        database.execute(schema)
        database.execute(f"INSERT INTO {sales} SELECT * FROM temp.saved_sales")
        for (sql,) in extras:
            database.execute(sql)
        for name, sequence in sequences:
            database.execute("DELETE FROM sqlite_sequence WHERE name = ?", (name,))
            database.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (name, sequence))
        for table in (lots, sales):
            if database.execute(f"PRAGMA foreign_key_check({table})").fetchone():
                raise IntegrityError("Invalid sale history after relisting migration")
        database.execute("DROP TABLE temp.saved_lots")
        database.execute("DROP TABLE temp.saved_sales")
    except Exception:
        database.execute("ROLLBACK TO allow_relisting")
        raise
    finally:
        database.execute("RELEASE allow_relisting")


def deadline(database, guid, *, kind="stack"):
    """Read the deadline for a named object, including in profiles without a market."""
    if not database.execute("SELECT 1 FROM sqlite_schema WHERE name = 'global_resale_deadlines'").fetchone():
        return 0
    row = database.execute(
        """
        SELECT available_at FROM global_resale_deadlines WHERE kind = ? AND guid = ?
    """,
        (kind, guid),
    ).fetchone()
    return row[0] if row else 0


def restrict(database, guid, available_at, *, kind="stack"):
    """Retain the latest restriction when quantities are combined."""
    if not available_at:
        return
    saved = database.execute(
        """
        INSERT INTO global_resale_deadlines (kind, guid, available_at) VALUES (?, ?, ?)
        ON CONFLICT(kind, guid) DO UPDATE SET available_at = MAX(available_at, excluded.available_at)
    """,
        (kind, guid, available_at),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the resale deadline")
