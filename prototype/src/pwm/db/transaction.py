"""Own one SQLAlchemy session and one SQLite transaction per world operation."""

from contextlib import contextmanager

from sqlalchemy.orm import Session


class WorldSession(Session):
    """Run existing SQLite writers on the very connection holding the ORM snapshot."""

    def execute(self, statement, params=None, **options):
        """Share unconverted SQLite statements with mapped queries during migration."""
        if isinstance(statement, str):
            connection = self.connection().connection.driver_connection
            return connection.execute(statement, () if params is None else params)
        return super().execute(statement, params, **options)

    def executemany(self, statement, parameters):
        """Keep batches of existing SQLite updates inside the current transaction."""
        return self.connection().connection.driver_connection.executemany(statement, parameters)


def has_transaction(database):
    """Check whether SQLite has actually opened a transaction on this connection."""
    if isinstance(database, Session):
        if not database.is_active or not database.in_transaction():
            return False
        database = database.connection().connection.driver_connection
    return database.in_transaction


@contextmanager
def transaction(engine, *, write=False):
    """Acquire the SQLite snapshot or write lock before reading game state.

    Args:
        engine: SQLAlchemy engine of the selected world.
        write: Reserve the single writer before checking game preconditions.

    Yields:
        The active session. Escaping exceptions roll back the entire operation.
    """
    with WorldSession(engine) as session, session.begin():
        session.connection().exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
        yield session
