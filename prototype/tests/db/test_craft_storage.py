"""Exercise craft persistence through direct SQLite and a world transaction."""

import sqlite3
from contextlib import closing

import pytest

from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game import global_craft as craft


@pytest.mark.parametrize("fishing", [None, 0, 4])
def test_rank_write_refusal_preserves_deposited_contribution(tmp_path, fishing):
    """Keep the original balance if creating the first saved rank is refused."""
    path = tmp_path / "store.db"
    engine = Accounts(path).engine
    levels = {craft.HERB_GATHERING: 1, craft.COOKING: 2, craft.PRODUCT_DRUG: 3}
    if fishing is not None:
        levels[craft.FISHING] = fishing
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO global_roles VALUES (1)")
        craft.initialize_craft(db)
        craft.save_craft_contribution(db, 1, 21)
        db.execute("CREATE TRIGGER skip BEFORE INSERT ON global_craft_ranks BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        craft.save_craft_ranks(db, 1, levels, 19)
    with transaction(engine, write=True) as db:
        assert craft.contribution_balance(db, 1, 0) == 21
        db.connection().exec_driver_sql("DROP TRIGGER skip")
        craft.save_craft_ranks(db, 1, levels, 19)
        craft.save_craft_contribution(db, 1, 17)
        craft.save_craft_state(db, 1, (12, 4, 2))
    with closing(sqlite3.connect(path)) as db:
        assert craft.contribution_balance(db, 1, 0) == 17
        assert craft.craft_state(db, 1, 99) == (12, 4, 2)
        assert not db.execute("SELECT 1 FROM global_craft_contribution").fetchall()
        ranks = db.execute(
            "SELECT role_id, gathering, cooking, contribution, product_drug, fishing FROM global_craft_ranks"
        ).fetchall()
        assert ranks == [(1, 1, 2, 17, 3, fishing)]
