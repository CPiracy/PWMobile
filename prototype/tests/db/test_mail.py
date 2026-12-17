"""Persist repeatable mail receipts independently of inbox visibility."""

import sqlite3

import pytest

from pwm.db.accounts import Accounts
from pwm.db.mail import Letter, Transfer
from pwm.db.transaction import transaction
from pwm.game.global_mail import claim, delete, inbox, initialize_mail, send_player_attachment
from pwm.game.global_shop import SILVER_COIN, WALLET_SCHEMA, wallet_balance


def test_transfer_is_repeatable_even_after_claim_and_deletion(tmp_path):
    """Retry a failed receipt write and replay the same transfer after deletion without charging twice."""
    engine = Accounts(tmp_path / "post.db").engine
    body = {"recipient_id": 2, "message": "Refund", "request_id": "r2", "silver": 6}

    def send(db):
        """Submit the same six-silver attachment on each attempt.

        Args:
            db: Transaction holding the sender's wallet and recipient's mailbox.

        Returns:
            The transfer result, including the receipt and recipient account.

        Raises:
            sqlite3.IntegrityError: The trigger blocked the outgoing mail record.
        """
        return send_player_attachment(db, "a", 1, None, body, 110, starting_silver=10)

    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT, account_id TEXT)")
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO characters VALUES (1,'Eli','a'), (2,'Lou','b')")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1),(2)")
        connection.exec_driver_sql(WALLET_SCHEMA)
        initialize_mail(db)
        connection.exec_driver_sql(
            "CREATE TRIGGER reject BEFORE INSERT ON lab_player_mail BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        send(db)
    with transaction(engine, write=True) as db:
        assert wallet_balance(db, 1, SILVER_COIN, 10) == 10
        assert inbox(db, 2, 111) == []
        db.connection().exec_driver_sql("DROP TRIGGER reject")
        receipt, _, _, letter, account = send(db)
        assert account == "b"
        assert not delete(db, 2, letter.guid, 111)
        assert claim(db, 2, letter.guid, 111, None, {SILVER_COIN: 0}).balances[SILVER_COIN] == 6
        assert delete(db, 2, letter.guid, 112)
    with transaction(engine, write=True) as db:
        assert send(db) == (receipt, {}, {}, None, None)
        assert db.get(Transfer, (1, "r2")).mail_guid == letter.guid
        assert db.get(Letter, letter.guid).deleted == 1
        assert inbox(db, 2, 120) == []
        assert wallet_balance(db, 1, SILVER_COIN, 10) == 4
        assert wallet_balance(db, 2, SILVER_COIN, 0) == 6
