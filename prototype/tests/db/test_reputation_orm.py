"""Check the daily reputation quota with a regular SQLAlchemy session."""

from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import global_reputation as reputation
from pwm.protocol.catalog import command_type


def test_reputation_day_change(tmp_path):
    """Reset the item quota without losing the total at a world day boundary."""
    engine = Accounts(tmp_path / "reputation.db").engine
    quota = reputation.DAILY_ITEM_LIMIT
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1)")
        run_ddl(db, reputation.SCHEMA)
        assert reputation.sync(db, 1, 0) is None
        assert reputation.sync(db, 1, 0, credit=quota)
        assert reputation.sync(db, 1, 0, credit=1) is None
    with Session(engine) as db, db.begin():
        packet = command_type(reputation.SYNC).FromString(reputation.sync(db, 1, 86400, credit=7))
        assert (packet.f1, packet.f2, packet.f4) == (quota + 7, 7, 7)
