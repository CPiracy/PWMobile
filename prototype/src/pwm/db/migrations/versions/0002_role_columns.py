"""Upgrade optional role data without creating game tables for HTTP-only worlds."""

import sqlalchemy as sa
from alembic import op

revision = "0002_role_columns"
down_revision = "0001_accounts"


def upgrade():
    """Preserve existing player state and add missing columns from pre-Alembic worlds."""
    db = sa.inspect(op.get_bind())
    if db.has_table("global_roles"):
        existing = {column["name"] for column in db.get_columns("global_roles")}
        for column in (
            sa.Column("appearance", sa.LargeBinary, nullable=False, server_default=sa.text("X''")),
            sa.Column("ground_profile", sa.Text),
            sa.Column("scene_class", sa.Integer),
            sa.Column("scene_instance", sa.Integer),
            sa.Column("skill_soul", sa.Integer, sa.CheckConstraint("skill_soul BETWEEN 0 AND 2147483647")),
            sa.Column("divinity", sa.Integer, sa.CheckConstraint("divinity >= 0")),
        ):
            if column.name not in existing:
                op.add_column("global_roles", column)
    if db.has_table("global_role_stats"):
        existing = {column["name"] for column in db.get_columns("global_role_stats")}
        if "luck" not in existing:
            op.add_column(
                "global_role_stats",
                sa.Column("luck", sa.Integer, sa.CheckConstraint("luck BETWEEN -2147483648 AND 2147483647")),
            )
