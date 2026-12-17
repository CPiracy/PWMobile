"""Check account ownership through a plain Session before starting the game service."""

from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from pwm.api.local_world import WorldHandler
from pwm.db.accounts import Accounts
from pwm.game import global_character_names as names
from pwm.game.local_rules import RuleError
from pwm.protocol.catalog import command_type


def test_http_owner_and_suggested_names_use_uncommitted_characters(tmp_path):
    """The same write snapshot must exclude all claimed names and deny another owner."""
    accounts = Accounts(tmp_path / "characters.db")
    accounts.upgrade()
    with Session(accounts.engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql(
            "INSERT INTO characters(id, name, name_key, account_id) VALUES(?, ?, ?, ?)",
            [
                (index, name.upper(), name.casefold(), "owner")
                for index, name in enumerate(names.NAME_CANDIDATES[:-1], 1)
            ],
        )
        owned = WorldHandler.owned_character(None, db, SimpleNamespace(id="owner"), 1)
        assert dict(owned) == {"id": 1, "name": names.NAME_CANDIDATES[0].upper()}
        with pytest.raises(RuleError, match="character_not_found"):
            WorldHandler.owned_character(None, db, SimpleNamespace(id="other"), 1)
        response = command_type(names.NAME_SUGGESTIONS).FromString(names.random_names_packet(db))
        assert list(response.f1) == [names.NAME_CANDIDATES[-1]]
        assert not response.f2
