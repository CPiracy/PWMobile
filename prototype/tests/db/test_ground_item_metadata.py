"""Keep ranked item identity during reversible ground transfers."""

from functools import partial

from pwm.api.local_world import LocalWorldServer
from pwm.db import fate
from pwm.db.ground_items import expire_ground_drops
from pwm.db.migrations import fate_triggers
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_ground_items import claim_ground_drop, place_ground_drop
from pwm.game.global_inventory import BagItem, BagProfile, consume_item_stack, load_bag


def test_ground_transfer_preserves_rank_until_the_item_expires(tmp_path, monkeypatch):
    """Refresh legacy triggers and preserve a rank through a reversible drop.

    Args:
        tmp_path: Directory for an isolated persistent world.
        monkeypatch: Fixture for simulating the previous trigger installation.
    """
    charm, material = 970501, 970502
    bag = BagProfile(
        4,
        {charm: BagItem(1, False, pickup_bound=False, discardable=True), material: BagItem(1, True)},
    )
    scene = Scene(1, (0, 0, 0))
    launch = partial(
        GlobalGameServer,
        port=0,
        scene=scene,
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
    )
    open_world = partial(LocalWorldServer, tmp_path / "world.db", port=0, accounts={"local": "x" * 32})
    with open_world() as world, monkeypatch.context() as legacy:
        legacy.setattr(
            fate_triggers,
            "ITEM_CONTAINERS",
            tuple(table for table in fate_triggers.ITEM_CONTAINERS if table != "global_ground_drops"),
        )
        with launch(world) as game:
            account = world.account_for_session("local")
            role = game.create_role("local", "RankedItem", {2: 0, 3: 1}, [])["id"]
            other = game.create_role("local", "AnotherItem", {2: 0, 3: 1}, [])["id"]
            assert game.grant_item("local", role, charm, 1)
            assert game.grant_item("local", role, material, 1)
            with world.transaction() as database:
                guid = next(stack.guid for stack in load_bag(database, role).values() if stack.item_id == charm)
            equip = {"action": "equip", "slot": 1, "preset": 0, "guid": guid}
            game.fate_charm_state(account, role, equip)
            state = game.fate_charm_state(account, role, {"action": "upgrade", "guid": guid})
            assert (state["upgraded"], state["strength_bonus"]) == ([guid], 10)

    def transfer_to_ground(database, expires_at=None):
        """Create a whole-stack drop before consuming the owned stack.

        Args:
            database: Current write transaction.
            expires_at: Optional drop expiry time.
        """
        slot, stack = next((slot, stack) for slot, stack in load_bag(database, role).items() if stack.guid == guid)
        drop = place_ground_drop(
            database,
            role,
            scene,
            stack.item_id,
            stack.bound,
            stack.quantity,
            scene.spawn,
            source_guid=guid,
            expires_at=expires_at,
        )
        assert drop is not None
        consume_item_stack(database, role, slot, stack, stack.quantity)
        return drop

    with open_world() as world, launch(world) as game:
        account = world.account_for_session("local")
        with world.transaction(write=True) as database:
            drop = transfer_to_ground(database)
            assert fate.has_upgrade(database, guid)
            generated = place_ground_drop(database, role, scene, charm, False, 1, scene.spawn, expires_at=5)
            assert generated.source_guid is None
            assert expire_ground_drops(database, 5)[0][0] == generated.obj_id
            assert fate.has_upgrade(database, guid)
        assert game.fate_charm_state(account, role)["slots"] == {}

    with open_world() as world, launch(world) as game:
        account = world.account_for_session("local")
        with world.transaction(write=True) as database:
            assert fate.has_upgrade(database, guid)
            assert claim_ground_drop(database, other, scene, scene.spawn, bag, drop.obj_id, now=10) is None
            assert claim_ground_drop(database, role, scene, scene.spawn, bag, drop.obj_id, now=10) is not None
            assert fate.has_upgrade(database, guid)
            assert [(stack.item_id, stack.guid) for stack in load_bag(database, role).values()] == [(charm, guid)]
        assert game.fate_charm_state(account, role)["slots"] == {}
        state = game.fate_charm_state(account, role, equip)
        assert (state["upgraded"], state["strength_bonus"]) == ([guid], 10)
        with world.transaction(write=True) as database:
            expired = transfer_to_ground(database, expires_at=20)
            assert expire_ground_drops(database, 19) == []
            assert fate.has_upgrade(database, guid)
            assert expire_ground_drops(database, 20)[0][0] == expired.obj_id
            assert not fate.has_upgrade(database, guid)
            assert not load_bag(database, role)
