"""Exercise player-to-player tutorial offers in a caller-owned ORM session."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.game import local_trade as trade
from pwm.game.local_rules import RuleError


@pytest.fixture
def engine(tmp_path):
    """Create one seller, a second role of the seller and an unrelated buyer."""
    accounts = Accounts(tmp_path / "offers.db")
    accounts.upgrade()
    with Session(accounts.engine) as db, db.begin():
        trade.initialize(db)
        db.connection().exec_driver_sql(
            "INSERT INTO characters(id, name, name_key, account_id) VALUES "
            "(1, 'Rook', 'rook', 'red'), (2, 'Finch', 'finch', 'red'), (3, 'Pine', 'pine', 'blue')"
        )
    return accounts.engine


def test_offer_expiry_visibility_and_pending_decision(engine):
    """Keep JSON and old string terms readable and scope each decision to its participants."""
    bundle = {"items": {"herb": 2}, "coins": 8}
    with Session(engine) as db, db.begin():
        with pytest.raises(RuleError, match="character_not_found"):
            trade.open_offer(db, 1, (2, bundle, "ore"), 600)
        expired = trade.open_offer(db, 1, (3, bundle, "ore"), 600)
        active = trade.open_offer(db, 1, (3, "ore", bundle), 601)
    with Session(engine) as db, db.begin():
        now = 600 + trade.OFFER_SECONDS
        assert trade.snapshot(db, 2, now) == []
        assert trade.snapshot(db, 3, now) == [active, dict(expired, status="expired")]
        with pytest.raises(RuleError, match="trade_closed"):
            trade.pending_offer(db, 3, expired["id"], now, cancel=False)
        with pytest.raises(RuleError, match="trade_not_found"):
            trade.pending_offer(db, 1, active["id"], now, cancel=False)
        assert trade.pending_offer(db, 3, active["id"], now, cancel=False) == active
        assert trade.close_offer(db, active, "accepted") == dict(active, status="accepted")
        with pytest.raises(sqlite3.IntegrityError, match="close"):
            trade.close_offer(db, active, "cancelled")
    with Session(engine) as db:
        assert trade.snapshot(db, 1, 999)[0]["status"] == "accepted"


def test_rejected_close_rolls_back_the_new_offer(engine):
    """A trigger cannot leave an invisible accepted exchange in the campaign."""
    with pytest.raises(sqlite3.IntegrityError, match="close"), Session(engine) as db, db.begin():
        offer = trade.open_offer(db, 3, (1, "ore", "herb"), 10)
        db.connection().exec_driver_sql(
            "CREATE TRIGGER reject_close BEFORE UPDATE ON local_trades BEGIN SELECT RAISE(IGNORE); END"
        )
        trade.close_offer(db, offer, "accepted")
    with Session(engine) as db:
        assert trade.snapshot(db, 1, 11) == []
