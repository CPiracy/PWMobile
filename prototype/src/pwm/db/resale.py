"""Prevent resale until restrictions on the transferred stack or mail expire."""

from sqlite3 import IntegrityError

from sqlalchemy import CheckConstraint, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute, table_exists


class Restriction(Base):
    """Deadline attached to an inventory stack or its pending mail."""

    __tablename__ = "global_resale_deadlines"

    kind: Mapped[str] = mapped_column(CheckConstraint("kind IN ('mail', 'stack')"), primary_key=True)
    guid: Mapped[int] = mapped_column(primary_key=True)
    available_at: Mapped[int]


SCHEMA = create_table(Restriction)


def deadline(database, guid, *, kind="stack"):
    """Read the deadline for a named object, including in profiles without a market."""
    if not table_exists(database, Restriction.__tablename__):
        return 0
    query = select(Restriction.available_at).where(Restriction.kind == kind, Restriction.guid == guid)
    row = execute(database, query).fetchone()
    return row[0] if row else 0


def restrict(database, guid, available_at, *, kind="stack"):
    """Retain the latest restriction when quantities are combined."""
    if not available_at:
        return
    row = insert(Restriction).values(kind=kind, guid=guid, available_at=available_at)
    query = row.on_conflict_do_update(
        index_elements=[Restriction.kind, Restriction.guid],
        set_={"available_at": func.max(Restriction.available_at, row.excluded.available_at)},
    )
    change_one(database, query, "Could not save the resale deadline")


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
