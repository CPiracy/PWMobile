"""Exercise both gem ownership models with a plain SQLAlchemy session."""

import pytest
from sqlalchemy import delete, insert
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.equipment import EQUIPMENT_SCHEMA, Equipment
from pwm.db.query import run_ddl
from pwm.game import lab_gem_socket as gems
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, GemSocketRule, add_items, load_bag


@pytest.mark.parametrize("native", [False, True])
def test_gem_attachment(tmp_path, native):
    """Distinguish a gem following one item from a gem occupying the role's slot."""
    engine = Accounts(tmp_path / "socket.db").engine
    bag = BagProfile(1, {12: BagItem(5, True)})
    rule = GemSocketRule(21, 12, 3, min_level=5, native_role_slot=native)
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES (1)")
        for ddl in (BAG_SCHEMA, EQUIPMENT_SCHEMA, gems.ROLE_SCHEMA if native else gems.SCHEMA):
            run_ddl(db, ddl)
        item = insert(Equipment).values(character_id=1, slot=0, item_id=21, bound=1, quantity=1)
        db.execute(item.values(guid=10))
        stone = add_items(db, 1, bag, 12, 2)[0]
        if native:
            role = {"id": 1, "level": 5, "profession": gems.BLADEMASTER}
            assert gems.inlay_role_gem(db, role, rule, stone.guid)
            assert not gems.inlay_role_gem(db, role, rule, stone.guid)
        else:
            for changed in (True, False):
                state, slots = gems.gem_socket_state(db, 1, 10, rule, stone.guid, equipment_slot=0, role_level=5)
                assert bool(slots) is changed
                assert state["gem_item_id"] == 12
        assert load_bag(db, 1)[0].quantity == 1
        assert gems.has_worn_gem(db, 1, rule, equipment_slot=0)
        db.execute(delete(Equipment).where(Equipment.guid == 10))
        assert not gems.has_worn_gem(db, 1, rule, equipment_slot=0)
        db.execute(item.values(guid=11))
        assert gems.has_worn_gem(db, 1, rule, equipment_slot=0) is native
