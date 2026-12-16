"""Exercise upgrades, slot choices and identity from a plain ORM session."""

from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.game import global_fate_presets as fate
from pwm.game.global_inventory import BAG_SCHEMA, load_bag


def test_fate_upgrade_and_slots_share_the_caller_transaction(tmp_path):
    """Keep earlier preset changes when a later charge has to roll back."""
    engine = Accounts(tmp_path / "fate.db").engine
    allowed = {2: {7}}
    costs = {"item_ids": {7}, "material_id": 8, "quantity": 3}
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1), (2)")
        connection.exec_driver_sql(BAG_SCHEMA)
        connection.exec_driver_sql("INSERT INTO global_bag VALUES(42,1,1,7,0,1),(43,1,2,8,1,5)")
        connection.exec_driver_sql(fate.SCHEMA)
        fate.create_slot_schema(db)
        fate.create_upgrade_schema(db)
        connection.exec_driver_sql(
            "CREATE TRIGGER skip_rank BEFORE INSERT ON global_fate_item_upgrades BEGIN SELECT RAISE(IGNORE); END"
        )
        fate.snapshot(db, 1, selected=1)
        assert fate.update_slot(db, 1, 1, 2, 42, allowed_slots=allowed)
        assert not fate.update_slot(db, 2, 0, 2, 42, allowed_slots=allowed)
        assert fate.upgrade(db, 1, 42, **costs) is None
        assert load_bag(db, 1)[2].quantity == 5
    with Session(engine) as db, db.begin():
        assert fate.active_preset(db, 1) == 1
        assert fate.slots(db, 1, allowed_slots=allowed) == {2: 42}
        assert not fate.upgraded(db, 42)
        db.connection().exec_driver_sql("DROP TRIGGER skip_rank")
        assert fate.upgrade(db, 1, 42, **costs) is not None
        assert fate.upgraded(db, 42)
        assert fate.upgrade(db, 1, 42, **costs) is None
        assert load_bag(db, 1)[2].quantity == 2
        db.connection().exec_driver_sql("DELETE FROM global_bag WHERE guid=42")
        assert not fate.slots(db, 1, allowed_slots=allowed)
        assert not fate.upgraded(db, 42)
