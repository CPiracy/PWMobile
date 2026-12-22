"""Check rank and preset state survive transfers and schema refresh."""

from functools import partial

from pwm.api.local_world import LocalWorldServer
from pwm.db import fate
from pwm.db.migrations import fate_triggers
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_inventory import (
    EQUIPPED_CONTAINER_SLOT,
    BagItem,
    BagProfile,
    EquipmentRule,
    EquippedContainer,
    load_bag,
)


def test_container_transfer_preserves_rank_after_schema_refresh(tmp_path, monkeypatch):
    """Keep a ranked item across storage and restarts, clearing its selection.

    Args:
        tmp_path: Directory for an isolated persistent world.
        monkeypatch: Fixture for simulating the previous trigger installation.
    """
    charm, material, sack = 970401, 970402, 970403
    bag = BagProfile(
        4,
        {charm: BagItem(1, True), material: BagItem(3, True), sack: BagItem(1, True)},
        {sack: EquipmentRule(EQUIPPED_CONTAINER_SLOT, 1, 100, -1)},
        container=EquippedContainer(sack, 2),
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
            "slots": {"1": [charm], "2": [charm]},
            "strength": 3,
            "resonance_strength": 1,
            "upgrade": {"item_id": material, "quantity": 1, "strength": 7},
        },
        starting_stats={
            "1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1},
        },
    )
    open_world = partial(LocalWorldServer, tmp_path / "world.db", port=0, accounts={"local": "x" * 32})
    with open_world() as world, monkeypatch.context() as legacy:
        legacy.setattr(
            fate_triggers,
            "ITEM_CONTAINERS",
            tuple(table for table in fate_triggers.ITEM_CONTAINERS if table != "global_equipped_container"),
        )
        with launch(world) as game:
            account = world.account_for_session("local")
            role = game.create_role("local", "RankedItem", {2: 0, 3: 1}, [])["id"]
            for item in (charm, material, sack):
                assert game.grant_item("local", role, item, 1)
            with world.transaction() as database:
                guids = {stack.item_id: stack.guid for stack in load_bag(database, role).values()}
            guid = guids[charm]
            game.equipped_container_state(account, role, operation=("equip", guids[sack]))
            equip = {"action": "equip", "slot": 1, "preset": 0, "guid": guid}
            game.fate_charm_state(account, role, equip)
            state = game.fate_charm_state(account, role, {"action": "upgrade", "guid": guid})
            assert (state["upgraded"], state["strength_bonus"]) == ([guid], 10)
            assert game.role_with_display_stats(game.role("local", role))["strength"] == 11

    with open_world() as world, launch(world) as game:
        account = world.account_for_session("local")
        game.equipped_container_state(account, role, operation=("deposit", guid))
        state = game.fate_charm_state(account, role)
        assert (state["slots"], state["strength_bonus"]) == ({}, 0)
        assert game.role_with_display_stats(game.role("local", role))["strength"] == 1
        with world.transaction() as database:
            assert fate.has_upgrade(database, guid)
            assert all(stack.item_id != material for stack in load_bag(database, role).values())

    with open_world() as world, launch(world) as game:
        account = world.account_for_session("local")
        with world.transaction() as database:
            assert fate.has_upgrade(database, guid)
        game.equipped_container_state(account, role, operation=("withdraw", guid))
        assert game.fate_charm_state(account, role)["slots"] == {}
        assert game.role_with_display_stats(game.role("local", role))["strength"] == 1
        with world.transaction() as database:
            assert fate.has_upgrade(database, guid)
            assert [(stack.item_id, stack.guid) for stack in load_bag(database, role).values()] == [(charm, guid)]
        state = game.fate_charm_state(account, role, equip)
        assert (state["slots"], state["upgraded"], state["strength_bonus"]) == ({1: guid}, [guid], 10)
        assert game.role_with_display_stats(game.role("local", role))["strength"] == 11
