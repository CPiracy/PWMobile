"""Preserve original item ranks through a full equipment swap."""

from functools import partial

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.db import fate
from pwm.db.errors import IntegrityError
from pwm.db.migrations import fate_triggers
from pwm.db.query import run_ddl
from pwm.game.global_equipment import load_equipment, move_equipment
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_inventory import BagItem, BagProfile, EquipmentRule, consume_item_stack, load_bag


def test_ranked_equipment_swap_preserves_both_items_and_rolls_back(tmp_path, monkeypatch):
    """Keep both upgraded identities despite occupied destination slots.

    Args:
        tmp_path: Directory for an isolated persistent world.
        monkeypatch: Fixture for simulating the previous trigger installation.
    """
    first, second, material, filler = 970601, 970602, 970603, 970604
    bag = BagProfile(
        3,
        {first: BagItem(1, True), second: BagItem(1, True), material: BagItem(2, True), filler: BagItem(1, True)},
        {item: EquipmentRule(0, 1, 100, -1) for item in (first, second)},
    )
    launch = partial(
        GlobalGameServer,
        port=0,
        scene=Scene(1, (0, 0, 0)),
        send_mask=b"x",
        bag=bag,
        fate_presets=True,
        fate_min_level=1,
        fate_charms={
            "slots": {"1": [first, second], "2": [first, second]},
            "strength": 3,
            "resonance_strength": 1,
            "upgrade": {"item_id": material, "quantity": 1, "strength": 7},
        },
    )
    open_world = partial(LocalWorldServer, tmp_path / "world.db", port=0, accounts={"local": "x" * 32})
    with open_world() as world, monkeypatch.context() as legacy:
        legacy.setattr(
            fate_triggers,
            "ITEM_CONTAINERS",
            tuple(table for table in fate_triggers.ITEM_CONTAINERS if table != "global_equipment"),
        )
        with launch(world) as game:
            account = world.account_for_session("local")
            role = game.create_role("local", "RankedItem", {2: 0, 3: 1}, [])["id"]
            for item, quantity in ((first, 1), (second, 1), (material, 2)):
                assert game.grant_item("local", role, item, quantity)
            with world.transaction() as database:
                guids = {stack.item_id: stack.guid for stack in load_bag(database, role).values()}
            equips = [
                {"action": "equip", "slot": slot, "preset": 0, "guid": guids[item]}
                for slot, item in enumerate((first, second), 1)
            ]
            for equip in equips:
                game.fate_charm_state(account, role, equip)
                state = game.fate_charm_state(account, role, {"action": "upgrade", "guid": equip["guid"]})
            assert set(state["upgraded"]) == {guids[first], guids[second]}
            assert state["strength_bonus"] == 21

    with open_world() as world, launch(world) as game:
        account = world.account_for_session("local")
        saved = game.role("local", role)
        with world.transaction(write=True) as database:
            assert move_equipment(database, bag, saved, guids[first], equip=True)
            assert all(fate.has_upgrade(database, guids[item]) for item in (first, second))
        assert game.grant_item("local", role, filler, 2)
        assert game.fate_charm_state(account, role)["slots"] == {2: guids[second]}
        with world.transaction(write=True) as database:
            before = load_bag(database, role)
            assert len(before) == bag.slots
            run_ddl(
                database,
                "CREATE TRIGGER reject_rank BEFORE INSERT ON global_fate_item_upgrades BEGIN SELECT RAISE(IGNORE); END",
            )
        with pytest.raises(IntegrityError, match="Fate rank"), world.transaction(write=True) as database:
            move_equipment(database, bag, saved, guids[second], equip=True)
        with world.transaction(write=True) as database:
            run_ddl(database, "DROP TRIGGER reject_rank")
            assert load_bag(database, role) == before
            assert load_equipment(database, role)[0].guid == guids[first]
            assert all(fate.has_upgrade(database, guids[item]) for item in (first, second))
        assert game.fate_charm_state(account, role)["slots"] == {2: guids[second]}
        with world.transaction(write=True) as database:
            assert move_equipment(database, bag, saved, guids[second], equip=True)
            assert all(fate.has_upgrade(database, guids[item]) for item in (first, second))
            assert len(load_bag(database, role)) == bag.slots
            assert load_equipment(database, role)[0].guid == guids[second]
        assert game.fate_charm_state(account, role)["slots"] == {}

    with open_world() as world, launch(world) as game:
        account = world.account_for_session("local")
        with world.transaction(write=True) as database:
            assert all(fate.has_upgrade(database, guids[item]) for item in (first, second))
            slot, stack = next(
                (slot, stack) for slot, stack in load_bag(database, role).items() if stack.item_id == filler
            )
            consume_item_stack(database, role, slot, stack, 1)
            assert move_equipment(database, bag, game.role("local", role), guids[second], equip=False)
            stacks = load_bag(database, role).values()
            assert {(stack.item_id, stack.guid) for stack in stacks if stack.item_id != filler} == {
                (first, guids[first]),
                (second, guids[second]),
            }
            assert all(fate.has_upgrade(database, guids[item]) for item in (first, second))
        assert game.fate_charm_state(account, role)["slots"] == {}
        for equip in equips:
            state = game.fate_charm_state(account, role, equip)
        assert set(state["upgraded"]) == {guids[first], guids[second]}
        assert state["strength_bonus"] == 21
