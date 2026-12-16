"""Require an active SQLite transaction before settling event rewards."""

import sqlite3

import pytest

from pwm.db.accounts import Accounts
from pwm.db.transaction import WorldSession
from pwm.game.local_auction_bid import advance_event_rewards


@pytest.mark.parametrize("autobegin", [False, True])
def test_reject_auction_outside_write_transaction(tmp_path, autobegin):
    """Do not process offline rewards before acquiring the caller's SQLite snapshot."""
    engine = Accounts(tmp_path / "settlements.db").engine
    with WorldSession(engine) as db:
        if autobegin:
            db.connection()
        with pytest.raises(sqlite3.IntegrityError, match="requires a settlement transaction"):
            advance_event_rewards(db, 100)
