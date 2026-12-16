"""SQLite account repository and versioned schema for the local world."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from unicodedata import normalize

from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from sqlalchemy import URL, create_engine, event, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import NullPool

_MIGRATION_LOCK = Lock()


class Base(DeclarativeBase):
    """Metadata for the tables owned by the account repository."""


class Account(Base):
    """Persisted password verifier for a registered local account."""

    __tablename__ = "registered_accounts"

    id: Mapped[str] = mapped_column(primary_key=True)
    salt: Mapped[bytes]
    password_hash: Mapped[bytes]


class Character(Base):
    """Ownership record shared with the existing game tables."""

    __tablename__ = "characters"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    name_key: Mapped[str] = mapped_column(unique=True)
    account_id: Mapped[str] = mapped_column(server_default="local")


def _foreign_keys(connection, _record):
    """Enforce SQLite foreign keys on each newly opened DBAPI connection."""
    connection.execute("PRAGMA foreign_keys=ON")


def _storage_error(context):
    """Preserve the SQLite error contract used by the local HTTP handlers."""
    if isinstance(context.original_exception, sqlite3.Error):
        raise context.original_exception from None


def _validate_schema(connection):
    """Check legacy and previously stamped files before committing any changes."""
    for table, key, required in (
        ("characters", "id", set(Character.__table__.columns.keys())),
        ("registered_accounts", "id", set(Account.__table__.columns.keys())),
        ("met_guide", "character_id", {"character_id"}),
    ):
        columns = connection.exec_driver_sql("SELECT name, pk, type FROM pragma_table_info(?)", (table,)).all()
        missing = required.difference(column.name for column in columns)
        if missing:
            raise sqlite3.OperationalError(f"Incompatible {table}: missing {', '.join(sorted(missing))}")
        primary = [column for column in columns if column.pk]
        if len(primary) != 1 or primary[0].name != key:
            raise sqlite3.OperationalError(f"Incompatible {table}: expected primary key {key}")
        if table == "characters" and primary[0].type.upper() != "INTEGER":
            raise sqlite3.OperationalError("Incompatible characters: expected INTEGER PRIMARY KEY")

    indexes = connection.exec_driver_sql(
        """SELECT name, origin FROM pragma_index_list('characters') WHERE "unique" = 1 AND partial = 0"""
    ).all()
    if any(index.origin == "pk" for index in indexes):
        raise sqlite3.OperationalError("Incompatible characters: id must be an alias for rowid")
    for name, _ in indexes:
        keys = connection.exec_driver_sql("SELECT name FROM pragma_index_info(?)", (name,)).scalars()
        if list(keys) == ["name_key"]:
            return
    raise sqlite3.OperationalError("Incompatible characters: expected unique name_key")


class Accounts:
    """Open a fresh SQLite connection per operation and release it on exit."""

    def __init__(self, path):
        """Configure a file-backed SQLite engine without opening the database."""
        url = URL.create("sqlite", database=str(path))
        self.engine = create_engine(url, poolclass=NullPool, connect_args={"timeout": 1})
        event.listen(self.engine, "connect", _foreign_keys)
        event.listen(self.engine, "handle_error", _storage_error)

    def upgrade(self):
        """Apply bundled revisions atomically, including legacy SQLite DDL."""
        config = Config()
        config.set_main_option("script_location", str(Path(__file__).with_name("migrations")).replace("%", "%%"))
        with _MIGRATION_LOCK, self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            config.attributes["connection"] = connection
            try:
                command.upgrade(config, "head")
            except CommandError as error:
                raise sqlite3.OperationalError(f"Cannot upgrade world database: {error}") from error
            _validate_schema(connection)

    def identifiers(self):
        """Return registered IDs for startup checks against provisioned accounts."""
        with Session(self.engine) as session:
            return set(session.scalars(select(Account.id)))

    def register(self, account_id, salt, digest):
        """Reserve an account name unless a character or another registration owns it.

        Args:
            account_id: Validated account identifier.
            salt: Random bytes used for this password verifier.
            digest: Password verifier calculated by the authentication service.

        Returns:
            True after committing a new account, False on a name conflict.
        """
        with Session(self.engine) as session, session.begin():
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            owner = select(Character.id).where(Character.account_id == account_id).limit(1)
            if session.get(Account, account_id) is not None or session.scalar(owner) is not None:
                return False
            session.add(Account(id=account_id, salt=salt, password_hash=digest))
        return True

    def credentials(self, account_id):
        """Load the stored verifier for one local account.

        Args:
            account_id: Validated account identifier.

        Returns:
            Salt and digest, or None for an unknown account.
        """
        with Session(self.engine) as session:
            account = session.get(Account, account_id)
            return (account.salt, account.password_hash) if account else None

    def characters(self, account_id):
        """List the public names and IDs owned by one local account."""
        query = select(Character.id, Character.name).where(Character.account_id == account_id).order_by(Character.id)
        with Session(self.engine) as session:
            return [dict(row) for row in session.execute(query).mappings()]

    @contextmanager
    def new_character(self, account_id, name):
        """Reserve a name and allow a game role to join the same transaction.

        Args:
            account_id: Owner of the new character.
            name: Requested display name.

        Yields:
            Character identity and a borrowed connection for initializing game state.

        Raises:
            ValueError: The normalized name is empty, too long or contains control characters.
            sqlite3.IntegrityError: A character already has the same normalized name.
        """
        if isinstance(name, str):
            name = normalize("NFC", name.strip())
        if not isinstance(name, str) or not 1 <= len(name) <= 32 or not name.isprintable():
            raise ValueError("Invalid character name")
        with Session(self.engine) as session, session.begin():
            connection = session.connection()
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            role = Character(name=name, name_key=normalize("NFC", name.casefold()), account_id=account_id)
            session.add(role)
            session.flush()
            database = connection.connection.driver_connection
            database.row_factory = sqlite3.Row
            yield {"id": role.id, "name": role.name}, database
