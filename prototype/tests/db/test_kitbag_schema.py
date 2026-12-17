"""Exercise Knapsack startup checks and the shared GUID sequence through a plain Session."""

import pytest
from sqlalchemy.orm import Session

from pwm.db import inventory
from pwm.db.accounts import Accounts


def test_reopen_knapsack_only_after_validating_slots_catalogue_and_identity(tmp_path):
    """Restore a distinct stack, prevent collisions and preserve GUIDs across a later sale."""
    engine = Accounts(tmp_path / "packs.db").engine
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(7)")
        connection.exec_driver_sql(inventory.BAG_SCHEMA)
        connection.exec_driver_sql("INSERT INTO global_bag VALUES(29,7,10,109,0,1)")
        with pytest.raises(ValueError, match="backpack slot"):
            inventory.initialize_kitbag(db, 10, {101})
        inventory.initialize_kitbag(db, 11, {101})
        connection.exec_driver_sql("INSERT INTO global_kitbag VALUES(29,7,3,101,0,1)")
        with pytest.raises(ValueError, match="missing"):
            inventory.initialize_kitbag(db, 11, {109})
        with pytest.raises(ValueError, match="GUID"):
            inventory.initialize_kitbag(db, 11, {101})
        connection.exec_driver_sql("UPDATE global_kitbag SET guid=33")
        inventory.initialize_kitbag(db, 11, {101})
        inventory.set_quantity(db, 7, 33, 0, kitbag=True)
        assert inventory.stack_count(db, 7) == 1
        assert inventory.stack_count(db, 9) == 0
    with Session(engine) as db:
        assert list(inventory.reserve_bag_guids(db, 1)) == [34]
