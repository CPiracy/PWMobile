"""Adopt existing account tables without rebuilding or deleting player data."""

import sqlalchemy as sa
from alembic import op

revision = "0001_accounts"
down_revision = None


def upgrade():
    """Initialize a fresh world or add ownership to an older characters table."""
    db = sa.inspect(op.get_bind())
    if not db.has_table("characters"):
        op.create_table(
            "characters",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("name", sa.Text, nullable=False),
            sa.Column("name_key", sa.Text, nullable=False, unique=True),
            sa.Column("account_id", sa.Text, nullable=False, server_default="local"),
        )
    elif "account_id" not in {column["name"] for column in db.get_columns("characters")}:
        op.add_column("characters", sa.Column("account_id", sa.Text, nullable=False, server_default="local"))
    op.create_index("characters_by_account", "characters", ["account_id", "id"], if_not_exists=True)
    if not db.has_table("met_guide"):
        op.create_table(
            "met_guide", sa.Column("character_id", sa.Integer, sa.ForeignKey("characters.id"), primary_key=True)
        )
    if not db.has_table("registered_accounts"):
        op.create_table(
            "registered_accounts",
            sa.Column("id", sa.Text, primary_key=True),
            sa.Column("salt", sa.LargeBinary, nullable=False),
            sa.Column("password_hash", sa.LargeBinary, nullable=False),
        )
