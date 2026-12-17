"""Check persistent talisman ownership using a regular SQLAlchemy session."""

from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import global_talismans as talismans
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items, load_bag
from pwm.game.global_shop import SILVER_COIN, WALLET_SCHEMA, wallet_balance
from pwm.protocol.catalog import command_type


def test_activation_survives_slot_change(tmp_path):
    """Keep the talisman identity and debit items and currency only once."""
    engine = Accounts(tmp_path / "talismans.db").engine
    bag = BagProfile(1, {38051: BagItem(99, True)})
    item = talismans.Talisman(45, 199, 38051, 50, 100, 38100, 1)
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1)")
        run_ddl(db, "CREATE TABLE global_role_stats (character_id INTEGER PRIMARY KEY, level INTEGER)")
        run_ddl(db, "INSERT INTO global_role_stats VALUES(1,199)")
        for ddl in (BAG_SCHEMA, WALLET_SCHEMA, talismans.SCHEMA):
            run_ddl(db, ddl)
        add_items(db, 1, bag, 38051, 55)
        request = command_type(talismans.ACTIVATE)(f1=1).SerializeToString()
        assert talismans.activate(db, 1, {1: item}, 199, 120, bag, request)
    with Session(engine) as db, db.begin():
        request = command_type(talismans.ACTIVATE)(f1=2).SerializeToString()
        assert not talismans.activate(db, 1, {2: item}, 199, 120, bag, request)
        assert talismans.owned(db, 1) == {45}
        assert wallet_balance(db, 1, SILVER_COIN, 120) == 20
        assert load_bag(db, 1)[0].quantity == 5
