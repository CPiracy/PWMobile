"""Upgrade legacy SQLite lots while preserving profile-specific schema objects."""

import re

from sqlalchemy import column, delete, func, select, table
from sqlalchemy.dialects.sqlite import insert

from pwm.db.errors import IntegrityError
from pwm.db.query import drop_table, execute, run_ddl, table_columns, table_exists, table_sql
from pwm.db.transaction import savepoint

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
        sequences = []
        if table_exists(database, _SEQUENCE.name):
            sequences = execute(database, select(_SEQUENCE).where(_SEQUENCE.c.name.in_((lots, sales)))).fetchall()
        for name, saved in ((sales, "saved_sales"), (lots, "saved_lots")):
            source = table(name, *(column(key) for key in sorted(table_columns(database, name))))
            execute(database, select(source).into(saved, temporary=True))
        drop_table(database, sales)
        drop_table(database, lots)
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
        drop_table(database, "saved_lots", schema="temp")
        drop_table(database, "saved_sales", schema="temp")
