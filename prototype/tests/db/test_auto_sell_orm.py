"""Check ordered destination preferences with a plain SQLAlchemy session."""

from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import global_auto_sell as sale


def test_move_preserves_order_and_switches(tmp_path):
    """Move one item without overwriting either destination's switch."""
    engine = Accounts(tmp_path / "auto_sell.db").engine
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1)")
        run_ddl(db, sale.SCHEMA)
        switch = sale.AutoSellSwitch(shop=0, enabled=True)
        assert sale.update(db, 1, sale.SELECT, switch.SerializeToString())
        chosen = sale.AutoSellSelection(shop=0, item_ids=[8, 3, 5])
        assert sale.update(db, 1, sale.SAVE, chosen.SerializeToString())
    with Session(engine) as db, db.begin():
        moved = sale.AutoSellSelection(shop=1, item_ids=[3, 6])
        assert len(sale.update(db, 1, sale.SAVE, moved.SerializeToString())) == 2
        assert sale.selections(db, 1) == {0: (True, [8, 5]), 1: (False, [3, 6])}
