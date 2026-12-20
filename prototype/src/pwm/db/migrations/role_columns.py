"""Reconcile optional role data in SQLite worlds, including restored game tables."""

import sqlalchemy as sa


def ensure_role_columns(operations):
    """Add the fields from revision 0002 to game tables that are present."""
    db = sa.inspect(operations.get_bind())
    if db.has_table("global_roles"):
        existing = {column["name"] for column in db.get_columns("global_roles")}
        for column in (
            sa.Column("appearance", sa.LargeBinary, nullable=False, server_default=sa.text("X''")),
            sa.Column("ground_profile", sa.Text),
            sa.Column("scene_class", sa.Integer),
            sa.Column("scene_instance", sa.Integer),
            sa.Column("public_line", sa.Boolean),
            sa.Column("skill_soul", sa.Integer, sa.CheckConstraint("skill_soul BETWEEN 0 AND 2147483647")),
            sa.Column("divinity", sa.Integer, sa.CheckConstraint("divinity >= 0")),
        ):
            if column.name not in existing:
                operations.add_column("global_roles", column)
    if db.has_table("global_role_stats"):
        existing = {column["name"] for column in db.get_columns("global_role_stats")}
        if "luck" not in existing:
            operations.add_column(
                "global_role_stats",
                sa.Column("luck", sa.Integer, sa.CheckConstraint("luck BETWEEN -2147483648 AND 2147483647")),
            )
