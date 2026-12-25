"""SQLite account repository and versioned schema for the local world."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from unicodedata import normalize

from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from sqlalchemy import URL, create_engine, event, func, insert, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import NullPool, QueuePool

from pwm.db.query import execute, named
from pwm.db.transaction import transaction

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


def open_database(path, *, pooled=False):
    """Open a configured SQLite connection for the world and offline tools.

    Args:
        path: Local world database file.
        pooled: Allow the pool to hand an idle connection to another thread.

    Returns:
        A connection with foreign keys enabled and explicit transaction boundaries.
    """
    connection = sqlite3.connect(path, timeout=1, isolation_level=None, check_same_thread=not pooled)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _enable_wal(connection, _record):
    """Allow readers during game writes without reducing SQLite durability.

    Args:
        connection: First physical connection of the pool.
        _record: Connection record supplied by SQLAlchemy.

    Raises:
        sqlite3.OperationalError: The file cannot use write-ahead logging.
    """
    if connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
        raise sqlite3.OperationalError("Game storage requires SQLite WAL support")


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
        info = func.pragma_table_info(table).table_valued("name", "pk", "type")
        columns = connection.execute(select(info)).all()
        missing = required.difference(column.name for column in columns)
        if missing:
            raise sqlite3.OperationalError(f"Incompatible {table}: missing {', '.join(sorted(missing))}")
        primary = [column for column in columns if column.pk]
        if len(primary) != 1 or primary[0].name != key:
            raise sqlite3.OperationalError(f"Incompatible {table}: expected primary key {key}")
        if table == "characters" and primary[0].type.upper() != "INTEGER":
            raise sqlite3.OperationalError("Incompatible characters: expected INTEGER PRIMARY KEY")

    listing = func.pragma_index_list("characters").table_valued("name", "origin", "unique", "partial")
    query = select(listing.c.name, listing.c.origin).where(listing.c.unique == 1, listing.c.partial == 0)
    indexes = connection.execute(query).all()
    if any(index.origin == "pk" for index in indexes):
        raise sqlite3.OperationalError("Incompatible characters: id must be an alias for rowid")
    for name, _ in indexes:
        index = func.pragma_index_info(name).table_valued("name")
        keys = connection.scalars(select(index.c.name))
        if list(keys) == ["name_key"]:
            return
    raise sqlite3.OperationalError("Incompatible characters: expected unique name_key")


def initialize_accounts(database):
    """Apply account migrations inside the current world startup transaction.

    Alembic installs a process-wide migration context. Serialize its work and
    leave the caller in charge of committing the SQLite transaction.

    Args:
        database: World session holding the SQLite write lock.

    Returns:
        Registered account IDs visible to the remaining startup checks.

    Raises:
        sqlite3.OperationalError: The existing database cannot be upgraded.
    """
    connection = database.connection()
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).with_name("migrations")).replace("%", "%%"))
    config.attributes["connection"] = connection
    try:
        with _MIGRATION_LOCK:
            command.upgrade(config, "head")
    except CommandError as error:
        raise sqlite3.OperationalError(f"Cannot upgrade world database: {error}") from error
    _validate_schema(connection)
    if (
        config.attributes.get("revision_changed")
        and connection.exec_driver_sql("PRAGMA foreign_key_check").first() is not None
    ):
        raise sqlite3.OperationalError("Cannot upgrade world database: Foreign key violations")
    return set(database.scalars(select(Account.id)))


def owned_character(database, account_id, character_id):
    """Read an owned campaign identity even when no TCP game profile exists."""
    query = select(Character.id, Character.name).where(Character.account_id == account_id, Character.id == character_id)
    return named(database, query).fetchone()


def character_owner(database, character_id):
    """Return the account owning the character, or None if it no longer exists.

    Args:
        database: Transaction containing the character row.
        character_id: World character identifier.

    Returns:
        The stored account identifier when the character exists.
    """
    return execute(database, select(Character.account_id).where(Character.id == character_id)).scalar_one_or_none()


def taken_names(database, candidates):
    """Look up normalized names without reserving any candidates."""
    query = select(Character.name_key).where(Character.name_key.in_(candidates))
    return {key for (key,) in execute(database, query)}


class Accounts:
    """Keep one transaction per operation, pooling connections only for a running game."""

    def __init__(self, path, *, creator=None, pooled=False):
        """Configure a file-backed SQLite engine without opening the database.

        Args:
            path: Local world database file.
            creator: Optional connection factory for the diagnostic server.
            pooled: Reuse game connections and enable WAL before opening the world.
        """
        url = URL.create("sqlite", database=str(path))
        self.write_lock = Lock() if pooled else None
        self.engine = create_engine(
            url,
            **({"poolclass": QueuePool, "pool_timeout": 1} if pooled else {"poolclass": NullPool}),
            creator=creator or (lambda: open_database(path, pooled=pooled)),
            isolation_level="SERIALIZABLE",
        )
        if pooled:
            event.listen(self.engine, "first_connect", _enable_wal)
        event.listen(self.engine, "handle_error", _storage_error)

    def close(self):
        """Release idle storage connections when the world stops."""
        self.engine.dispose()

    def upgrade(self):
        """Apply bundled revisions outside a running world in a single transaction."""
        with transaction(self, write=True) as database:
            initialize_accounts(database)

    def identifiers(self):
        """Return the registered account IDs of an initialized world."""
        with transaction(self) as session:
            return set(session.scalars(select(Account.id)))

    def register(self, account_id, salt, digest):
        """Reserve an account name unless a character or another registration owns it.

        Args:
            account_id: Validated account identifier.
            salt: Random bytes used for this password verifier.
            digest: Password verifier calculated by the authentication service.

        Returns:
            True after committing a new account, False on a name conflict.

        Raises:
            sqlite3.OperationalError: The account insert did not produce an identity.
        """
        with transaction(self, write=True) as session:
            owner = select(Character.id).where(Character.account_id == account_id).limit(1)
            if session.get(Account, account_id) is not None or session.scalar(owner) is not None:
                return False
            account = insert(Account).values(id=account_id, salt=salt, password_hash=digest)
            if session.scalar(account.returning(Account.id)) is None:
                raise sqlite3.OperationalError("Could not register account")
        return True

    def credentials(self, account_id):
        """Load the stored verifier for one local account.

        Args:
            account_id: Validated account identifier.

        Returns:
            Salt and digest, or None for an unknown account.
        """
        with transaction(self) as session:
            account = session.get(Account, account_id)
            return (account.salt, account.password_hash) if account else None

    def characters(self, account_id):
        """List the public names and IDs owned by one local account."""
        query = select(Character.id, Character.name).where(Character.account_id == account_id).order_by(Character.id)
        with transaction(self) as session:
            return [dict(row) for row in session.execute(query).mappings()]

    @contextmanager
    def new_character(self, account_id, name):
        """Reserve a name and allow a game role to join the same transaction.

        Args:
            account_id: Owner of the new character.
            name: Requested display name.

        Yields:
            Character identity and the active session for initializing game state.

        Raises:
            ValueError: The normalized name is empty, too long or contains control characters.
            sqlite3.IntegrityError: A character already has the same normalized name.
            sqlite3.OperationalError: The character insert did not produce an identity.
        """
        if isinstance(name, str):
            name = normalize("NFC", name.strip())
        if not isinstance(name, str) or not 1 <= len(name) <= 32 or not name.isprintable():
            raise ValueError("Invalid character name")
        with transaction(self, write=True) as session:
            role = insert(Character).values(
                name=name, name_key=normalize("NFC", name.casefold()), account_id=account_id
            )
            character_id = session.scalar(role.returning(Character.id))
            if character_id is None:
                raise sqlite3.OperationalError("Could not create character")
            yield {"id": character_id, "name": name}, session
