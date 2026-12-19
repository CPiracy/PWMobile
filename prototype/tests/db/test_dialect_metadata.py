"""Check the SQLAlchemy metadata shared by supported and prospective databases."""

import pytest
from sqlalchemy import create_mock_engine
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateIndex

from pwm.db import ground_items, guild, market, party_instances
from pwm.db.transaction import has_transaction


@pytest.mark.parametrize(
    ("model", "index_name", "condition"),
    [
        (ground_items.Drop, "global_ground_deadlines", "expires_at IS NOT NULL"),
        (ground_items.Drop, "global_ground_public", "public_at IS NOT NULL"),
        (ground_items.Drop, "global_ground_source", "source_guid IS NOT NULL"),
        (guild.Membership, "local_guild_members_one_guild", "accepted = 1"),
        (guild.Membership, "local_guild_invitations_by_character", "accepted = 0"),
        (market.MarketRecord, "global_market_active_owner", "closed = 0"),
        (party_instances.Instance, "active_instance_by_party", "status = 'active'"),
    ],
)
def test_partial_indexes_keep_their_scope(model, index_name, condition):
    """Preserve filters when compiling a mapped index for either database."""
    index = next(item for item in model.__table__.indexes if item.name == index_name)
    for dialect in (sqlite.dialect(), postgresql.dialect()):
        sql = str(CreateIndex(index).compile(dialect=dialect))
        assert sql.endswith(f" WHERE {condition}")


def test_logical_transaction_check_does_not_acquire_a_postgresql_connection():
    """Inspect an active SQLAlchemy unit of work before it needs a connection."""
    engine = create_mock_engine("postgresql://", lambda *args, **kwargs: None)
    with Session(engine) as session:
        assert not has_transaction(session)
        with session.begin():
            assert has_transaction(session)
        assert not has_transaction(session)
