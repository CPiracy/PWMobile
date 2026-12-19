"""Run mapped statements for the world and for stand-alone SQLite profile tools."""

import sqlite3

from alembic.ddl.base import AddColumn, RenameTable
from sqlalchemy import Column, Index, MetaData, Table, column, func, select, table
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateIndex, CreateTable, DropTable

_DIALECT = sqlite.dialect(paramstyle="named")


def upsert(database, target):
    """Build an insert supporting the active database's conflict handling.

    Args:
        database: World session or an existing offline SQLite connection.
        target: Mapped model or SQLAlchemy table receiving the insert.

    Returns:
        A dialect-specific SQLAlchemy insert with conflict methods.

    Raises:
        NotImplementedError: No conflict API is defined for the bound dialect.
    """
    dialect = "sqlite" if isinstance(database, sqlite3.Connection) else database.get_bind().dialect.name
    if dialect == "postgresql":
        return postgresql.insert(target)
    if dialect == "sqlite":
        return sqlite.insert(target)
    raise NotImplementedError(f"Upserts for {dialect}")


def run_ddl(database, statement):
    """Apply one schema statement using the current SQLite transaction."""
    if isinstance(database, Session):
        database.connection().exec_driver_sql(statement)
    else:
        database.execute(statement)


def add_column(database, field, *, legacy_default=None):
    """Install a missing mapped column without replacing an existing SQLite table.

    Args:
        database: Current world session or offline SQLite connection.
        field: Mapped column attribute, with its inline constraints and defaults.
        legacy_default: Default needed only when adding a simple, required column
            to a table that already contains rows.
    """
    column = field.property.columns[0]
    table_name = column.table.name
    if legacy_default is not None:
        column = Column(column.name, column.type, nullable=column.nullable, server_default=legacy_default)
    statement = AddColumn(table_name, column, inline_references=bool(column.foreign_keys))
    run_ddl(database, str(statement.compile(dialect=_DIALECT)))


def create_table(model):
    """Produce the same SQLite DDL for the world and isolated profile fixtures."""
    return str(CreateTable(model.__table__, if_not_exists=True).compile(dialect=_DIALECT))


def partial_index(name, field, *, where, unique=False):
    """Apply the same row filter to an index in both SQLAlchemy dialects.

    Args:
        name: Persistent index name.
        field: Indexed model attribute.
        where: SQLAlchemy predicate selecting rows to index.
        unique: Enforce uniqueness only among selected rows.

    Returns:
        An index attached to the mapped table.
    """
    return Index(name, field, unique=unique, sqlite_where=where, postgresql_where=where)


def create_index(index):
    """Build SQLite DDL with the mapped columns and any partial-index predicate."""
    return str(CreateIndex(index, if_not_exists=True).compile(dialect=_DIALECT))


def rename_table(database, model, name):
    """Rename an installed table within the startup transaction.

    Args:
        database: Current write session or offline SQLite connection.
        model: Mapped model whose table is being renamed.
        name: New name for the installed table.
    """
    run_ddl(database, str(RenameTable(model.__tablename__, name).compile(dialect=_DIALECT)))


def drop_table(database, name, *, schema=None, if_exists=False):
    """Remove a temporary legacy table within the startup transaction.

    Args:
        database: Current write session or offline SQLite connection.
        name: Name of the legacy table to drop.
        schema: Explicit SQLite namespace when a temporary table could shadow the target.
        if_exists: Allow a missing table during an idempotent upgrade.
    """
    statement = DropTable(Table(name, MetaData(), schema=schema), if_exists=if_exists)
    run_ddl(database, str(statement.compile(dialect=_DIALECT)))


_SCHEMA = table("sqlite_schema", column("type"), column("name"), column("sql"))
_TABLES = select(_SCHEMA.c.name).where(_SCHEMA.c.type == "table")


def table_names(database):
    """List installed features from the current transaction's SQLite catalog."""
    return {name for (name,) in execute(database, _TABLES)}


def table_sql(database, name):
    """Read the stored table definition when an older constraint may need rebuilding."""
    query = select(_SCHEMA.c.sql).where(_SCHEMA.c.type == "table", _SCHEMA.c.name == name)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def table_columns(database, name):
    """Inspect an optional legacy table without interpolating its name into SQL."""
    info = func.pragma_table_info(name).table_valued("name")
    return {field for (field,) in execute(database, select(info.c.name))}


def table_exists(database, name):
    """Check for a mapped model or a legacy table name on this connection."""
    name = getattr(name, "__tablename__", name)
    return execute(database, _TABLES.where(_SCHEMA.c.name == name)).fetchone() is not None


def execute(database, statement):
    """Run a mapped statement without acquiring a new connection.

    Args:
        database: World session or an existing SQLite connection owned by an offline tool.
        statement: SQLAlchemy statement with values bound by the repository.

    Returns:
        A result supporting iteration and fetchone, or a write result with its row count.
    """
    if isinstance(database, sqlite3.Connection):
        compiled = statement.compile(dialect=_DIALECT, compile_kwargs={"render_postcompile": True})
        return database.execute(compiled.string, compiled.params or {})
    return database.execute(statement)


def named(database, statement):
    """Expose named columns on ORM results and preserve the caller's SQLite row factory."""
    result = execute(database, statement)
    return result if isinstance(result, sqlite3.Cursor) else result.mappings()


def change_one(database, statement, error):
    """Abort the caller's transaction if a required write was skipped.

    Args:
        database: Current unit of work.
        statement: Insert, update or delete expected to affect one record.
        error: Operation-specific explanation for a failed write.

    Returns:
        Write result containing the affected row count.

    Raises:
        sqlite3.IntegrityError: The number of affected rows differs from one.
    """
    result = execute(database, statement)
    if result.rowcount != 1:
        raise sqlite3.IntegrityError(error)
    return result


def insert_key(database, statement, error):
    """Return the primary key of one required insert.

    Args:
        database: Current write session or offline SQLite connection.
        statement: Insert into a table with a single integer primary key.
        error: Operation-specific explanation if the insert was skipped.

    Returns:
        The generated or explicitly supplied primary key.
    Raises:
        sqlite3.IntegrityError: The insert did not affect exactly one row.
    """
    result = change_one(database, statement, error)
    if isinstance(result, sqlite3.Cursor):
        return result.lastrowid
    return result.inserted_primary_key[0]


def execute_many(database, statement, parameters):
    """Run an ordered batch on the active connection and count the changed rows.

    Args:
        database: Current write session or an offline SQLite connection.
        statement: Table update with named bind parameters.
        parameters: Ordered list of bind values for each execution.

    Returns:
        Total number of rows affected.
    """
    if not parameters:
        return 0
    if isinstance(database, sqlite3.Connection):
        compiled = statement.compile(dialect=_DIALECT)
        return database.executemany(compiled.string, [compiled.construct_params(row) for row in parameters]).rowcount
    return database.connection().execute(statement, parameters).rowcount
