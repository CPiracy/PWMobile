"""Check title acquisition, ownership and display with a plain SQLAlchemy session."""

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import global_titles as titles
from pwm.game.local_rules import RuleError


def test_hide_preserves_earned_titles(tmp_path):
    """Preserve acquisition order and explicit hiding after another title is earned."""
    engine = Accounts(tmp_path / "titles.db").engine
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE characters (id INTEGER PRIMARY KEY, account_id TEXT)")
        run_ddl(db, "INSERT INTO characters VALUES(1,'local')")
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1)")
        run_ddl(db, titles.TITLE_SCHEMA)
        run_ddl(db, titles.TITLE_SELECTION_SCHEMA)
        assert titles.award_title(db, 1, 21, 100)
        assert not titles.award_title(db, 1, 21, 101)
        with pytest.raises(RuleError):
            titles.title_state(db, "other", 1, None)
        assert titles.title_state(db, "local", 1, None)[0]["active_title"] == 21
        assert titles.title_state(db, "local", 1, {"title_id": None})[1]
    with Session(engine) as db, db.begin():
        assert titles.award_title(db, 1, 13, 110)
        state, changed = titles.title_state(db, "local", 1, None)
        assert not changed and state["active_title"] is None
        assert state["titles"] == [{"title_id": 21, "acquired_at": 100}, {"title_id": 13, "acquired_at": 110}]
        assert titles.selected_title(db, 1, titles.load_titles(db, 1)) == 0
