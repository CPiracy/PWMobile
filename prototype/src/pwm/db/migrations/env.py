"""Run Alembic inside the transaction supplied by the world server."""

from alembic import context
from alembic.operations import Operations
from alembic.util import CommandError

from pwm.db.migrations.role_columns import ensure_role_columns

context.configure(connection=context.config.attributes["connection"], transactional_ddl=True)
with context.begin_transaction():
    migration = context.get_context()
    previous = migration.get_current_revision()
    context.run_migrations()
    if previous is not None:
        ensure_role_columns(Operations(migration))
    expected = context.get_head_revision()
    if previous != expected:
        current = migration.get_current_revision()
        if current != expected:
            raise CommandError(f"Migration revision mismatch: expected {expected}, found {current}")
        context.config.attributes["revision_changed"] = True
