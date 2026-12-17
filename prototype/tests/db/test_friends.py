"""Exercise friendship queries against ORM sessions and the standalone SQLite reader."""

from contextlib import closing

import pytest
from sqlalchemy.orm import Session

from pwm.api.local_world import LocalWorldServer
from pwm.db.accounts import Character
from pwm.game import local_friends as friends


@pytest.mark.parametrize("mapped", [True, False], ids=["orm", "sqlite"])
def test_friend_message_rollback(tmp_path, mapped):
    """Make writes immediately visible and undo blocks, invitations and messages as one unit."""
    with LocalWorldServer(tmp_path / "friends.db", port=0, allow_registration=True) as world:
        with Session(world.account_store.engine) as setup, setup.begin():
            for key, name in enumerate(("Aster", "Beryl"), 1):
                setup.add(Character(id=key, name=name, name_key=name.lower(), account_id=name))

        def connection():
            """Open a fresh reader for the selected storage interface.

            Returns:
                A context manager for the ORM session or standalone SQLite connection.
            """
            return Session(world.account_store.engine) if mapped else closing(world.connect())

        with connection() as database:
            if mapped:
                database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            else:
                database.execute("BEGIN IMMEDIATE")
            friends.apply(database, 2, "Beryl", {"action": "invite", "target": 1})
            assert friends.snapshot(database, 1)["incoming"] == [{"id": 2, "name": "Beryl"}]
            friends.apply(database, 1, "Aster", {"action": "accept", "target": 2})
            message = {"recipient_id": 1, "text": "Hi", "request_id": "first"}
            receipt = friends.send_message(database, 2, message)
            assert friends.inbox(database, 1)[0]["id"] == receipt["id"]
            friends.apply(database, 1, "Aster", {"action": "block", "target": 2})
            assert friends.inbox(database, 1) == []
            assert friends.send_message(database, 2, message) == receipt
            assert friends.blocked_chat_recipient_ids(database, 2) == {1}
            assert friends.blocked_chat_sender_ids(database, 1) == {2}
            database.rollback()

        with connection() as database:
            assert friends.snapshot(database, 1) == {"friends": [], "incoming": [], "outgoing": [], "blocked": []}
            assert friends.inbox(database, 1) == []
