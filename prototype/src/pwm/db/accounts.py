"""SQLite account repository and versioned schema for the local world."""

import sqlite3
from pathlib import Path
from threading import Lock

from alembic import command
from alembic.config import Config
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
            command.upgrade(config, "head")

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
