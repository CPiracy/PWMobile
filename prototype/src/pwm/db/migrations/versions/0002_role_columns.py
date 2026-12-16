"""Upgrade optional role data without creating game tables for HTTP-only worlds."""

from alembic import op

from pwm.db.migrations.role_columns import ensure_role_columns

revision = "0002_role_columns"
down_revision = "0001_accounts"


def upgrade():
    """Preserve existing player state when adopting the current role columns."""
    ensure_role_columns(op)
