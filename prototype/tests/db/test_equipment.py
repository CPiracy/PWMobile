"""Moves across pack, equipment and container preserve one stack identifier."""

import sqlite3

import pytest

from pwm.db.accounts import Accounts
from pwm.db.equipment import ContainerStack, Equipment
from pwm.db.inventory import BagStack
from pwm.db.transaction import transaction
from pwm.game.global_equipment import (
    EQUIPMENT_SCHEMA,
    EQUIPPED_CONTAINER_SCHEMA,
    load_equipment,
    move_container_stack,
    move_equipment,
)
from pwm.game.global_inventory import (
    BAG_SCHEMA,
    EQUIPPED_CONTAINER_SLOT,
    BagItem,
    BagProfile,
    EquipmentRule,
    EquippedContainer,
    add_items,
    load_bag,
)


def test_container_rollback_and_return(tmp_path):
    """Rollback a failed deposit and refuse to unequip a sack until it is emptied."""
    engine = Accounts(tmp_path / "sack.db").engine
    bag = BagProfile(
        2,
        {5: BagItem(1, False), 7: BagItem(10, True)},
        {5: EquipmentRule(EQUIPPED_CONTAINER_SLOT, 1, 100, -1)},
        container=EquippedContainer(5, 2),
    )
    role = {"id": 1, "level": 3, "profession": 1}
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1), (2)")
        for ddl in (BAG_SCHEMA, EQUIPMENT_SCHEMA, EQUIPPED_CONTAINER_SCHEMA):
            connection.exec_driver_sql(ddl)
        sack = add_items(db, 1, bag, 5, 1)[0]
        goods = add_items(db, 1, bag, 7, 3)[1]
        assert move_equipment(db, bag, role, sack.guid, equip=True)
        connection.exec_driver_sql(
            "CREATE TRIGGER refuse BEFORE INSERT ON global_equipped_container BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        move_container_stack(db, bag, 1, sack.guid, goods.guid, deposit=True)
    with transaction(engine, write=True) as db:
        db.connection().exec_driver_sql("DROP TRIGGER refuse")
        assert load_bag(db, 1) == {1: goods}
        assert load_equipment(db, 1) == {EQUIPPED_CONTAINER_SLOT: sack}
        assert move_container_stack(db, bag, 1, sack.guid, goods.guid, deposit=True) == {1: None}
        assert move_equipment(db, bag, role, sack.guid, equip=False) is None
        assert move_container_stack(db, bag, 2, sack.guid, goods.guid, deposit=False) is None
    with transaction(engine, write=True) as db:
        assert db.get(Equipment, sack.guid).character_id == 1
        assert db.get(ContainerStack, goods.guid).quantity == 3
        assert move_container_stack(db, bag, 1, sack.guid, goods.guid, deposit=False) == {0: goods}
        assert move_equipment(db, bag, role, sack.guid, equip=False)
    with transaction(engine) as db:
        assert db.get(BagStack, sack.guid).slot == 1
        assert db.get(BagStack, goods.guid).slot == 0
        assert db.get(ContainerStack, goods.guid) is None
        assert db.get(Equipment, sack.guid) is None
