"""Prevent resale until restrictions on the transferred stack or mail expire."""

import re
from sqlite3 import IntegrityError

from sqlalchemy import CheckConstraint, column, delete, func, select, table
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute, run_ddl, table_columns, table_exists, table_sql
from pwm.db.transaction import savepoint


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


_SCHEMA = table("sqlite_schema", column("tbl_name"), column("type"), column("sql"))
_SEQUENCE = table("sqlite_sequence", column("name"), column("seq"))
_SOURCE_CONSTRAINT = re.compile(
    r"""'(?:''|[^'])*'|"(?:""|[^"])*"|`(?:``|[^`])*`|\[[^]]*\]|--[^\n]*|/\*[\s\S]*?\*/"""
    r'|(?P<column>[(,]\s*(?:source_guid|"source_guid"|`source_guid`|\[source_guid\])'
    r"\s+INTEGER\s+NOT\s+NULL)\s+UNIQUE(?=\s*[,)])",
    re.IGNORECASE | re.ASCII,
)


def _restore(database, name, ddl, saved):
    """Copy the original columns back by name, including any legacy extension fields."""
    run_ddl(database, ddl)
    names = sorted(table_columns(database, name))
    target = table(name, *(column(key) for key in names))
    source = table(saved, *(column(key) for key in names), schema="temp")
    execute(database, insert(target).from_select(names, select(source)))


def allow_relisting(database, lots, sales):
    """Remove the legacy inline uniqueness constraint on the source item.

    Keep the original table definition so extension columns survive. Matching
    entire literals and comments first prevents rewriting their contents.

    Args:
        database: Current world transaction or standalone SQLite connection.
        lots: Listing table to upgrade.
        sales: Receipt table referencing the listings.

    Raises:
        IntegrityError: Missing sale history or a foreign key violation after copying.
    """
    original = table_sql(database, lots) or ""
    updated = _SOURCE_CONSTRAINT.sub(lambda match: match["column"] or match[0], original)
    if updated == original:
        return
    receipt = table_sql(database, sales)
    if not receipt or not lots.isidentifier() or not sales.isidentifier():
        raise IntegrityError("Invalid sale history schema")
    with savepoint(database):
        extras = select(_SCHEMA.c.sql).where(
            _SCHEMA.c.tbl_name.in_((lots, sales)),
            _SCHEMA.c.type.in_(("index", "trigger")),
            _SCHEMA.c.sql.is_not(None),
        )
        definitions = execute(database, extras).fetchall()
        sequences = execute(database, select(_SEQUENCE).where(_SEQUENCE.c.name.in_((lots, sales)))).fetchall()
        run_ddl(database, f"CREATE TEMP TABLE saved_sales AS SELECT * FROM {sales}")
        run_ddl(database, f"CREATE TEMP TABLE saved_lots AS SELECT * FROM {lots}")
        run_ddl(database, f"DROP TABLE {sales}")
        run_ddl(database, f"DROP TABLE {lots}")
        _restore(database, lots, updated, "saved_lots")
        _restore(database, sales, receipt, "saved_sales")
        for (ddl,) in definitions:
            run_ddl(database, ddl)
        for name, sequence in sequences:
            execute(database, delete(_SEQUENCE).where(_SEQUENCE.c.name == name))
            execute(database, insert(_SEQUENCE).values(name=name, seq=sequence))
        for name in (lots, sales):
            violations = func.pragma_foreign_key_check(name).table_valued("rowid")
            if execute(database, select(violations.c.rowid)).fetchone():
                raise IntegrityError("Invalid sale history after relisting migration")
        run_ddl(database, "DROP TABLE temp.saved_lots")
        run_ddl(database, "DROP TABLE temp.saved_sales")
