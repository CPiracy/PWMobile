"""Run Alembic inside the transaction supplied by the world server."""

from alembic import context
from alembic.operations import Operations

from pwm.db.migrations.role_columns import ensure_role_columns

context.configure(connection=context.config.attributes["connection"], transactional_ddl=True)
with context.begin_transaction():
    migration = context.get_context()
    already_versioned = migration.get_current_revision() is not None
    context.run_migrations()
    if already_versioned:
        ensure_role_columns(Operations(migration))
