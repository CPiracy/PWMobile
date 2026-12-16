"""Check owner protection and public pickup with two real world connections."""

import sqlite3
from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.game.global_game import DELETE_OBJECT, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_ground_items import (
    claim_ground_drop,
    initialize_ground_drops,
    load_ground_drops,
    place_ground_drop,
)
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items, load_bag
from pwm.protocol.global_wire import integer, scalar_fields


@pytest.mark.parametrize("discard", [False, True])
def test_owner_reservation(tmp_path, discard):
    """Expose a tradable stack only after its deadline, then transfer it once.

    Args:
        tmp_path: Isolated world database and settings.
        discard: Drop an existing physical stack instead of spawning fresh loot.
    """
    path = tmp_path / "policy.toml"
    path.write_text("[game]\npickup_protection_seconds=3\nground_seconds=10" + ('\ndiscard="drop"' if discard else ""))
    settings = ConfigFiles.load([path]).model
    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"
    bag = BagProfile(
        1,
        {
            6000: BagItem(99, False, pickup_bound=False, discardable=True),
            6001: BagItem(99, True, pickup_bound=True, discardable=True),
        },
    )
    scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(600, 602, (0, 0, 0), 1, 0),))
    shop = {
        "shop_id": 91,
        "scene_class": 41,
        "npc_data_id": 602,
        "radius": 2,
        "starting_balances": {"0": 60},
        "offers": {"62": {"item_id": 6000, "buy_currency": 0, "buy_price": 20, "sell_currency": 0, "sell_price": 3}},
    }
    now = 1000

    def configured(world, *args, **kwargs):
        """Use shared scene visibility and a controlled world clock."""
        world.settings = settings
        world.clock = lambda: now
        return GlobalGameServer(world, *args, scene_players=True, **kwargs)

    def enter(client, name):
        """Acknowledge the scene and inventory before trying any pickups."""
        harness.take(client, 10003)
        role = harness.create(client, name)
        harness.read_scene(client, role, class_id=scene.class_id)
        client.send(10276, integer(1, 1))
        harness.take(client, 10870)
        harness.take(client, 11606)
        harness.take(client, 12432)
        return role

    with (
        harness.serve(scene, game_factory=configured, bag=bag, shop=shop) as (web, game),
        harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as owner,
        harness.connect(game, harness.ticket(web, fixture.OTHER_KEY)[1]) as guest,
        closing(web.connect()) as db,
    ):
        first = enter(owner, "DropOwner")
        second = enter(guest, "DropGuest")
        harness.take(owner, 12507)
        harness.take(guest, 12507)
        if discard:
            owner.send(12131, integer(1, 91) + integer(2, 62) + integer(3, 3))
            guid = dict(scalar_fields(harness.take(owner, 10408)[3]))[2]
            assert harness.take(owner, 12432) == {1: first, 10: 0}
            owner.send(10310, integer(1, guid))
            harness.take(owner, 10408)
        else:
            assert game.spawn_bag_drop("local", first, 6000, 3)
        obj = harness.take(owner, 11292)[1]
        guest.send(10483, integer(1, obj))
        assert harness.take(guest, 12749) == {1: obj, 2: 1}
        now += 3
        assert harness.take(guest, 11292)[1] == obj
        guest.send(10483, integer(1, obj))
        assert harness.take(guest, 10408)
        assert harness.take(guest, 12749) == {1: obj, 2: 0}
        assert harness.take(owner, DELETE_OBJECT)[1] == obj
        assert harness.take(guest, DELETE_OBJECT)[1] == obj
        stack = load_bag(db, second)[0]
        assert stack.item_id == 6000 and stack.quantity == 3 and not stack.bound
        if discard:
            assert stack.guid == guid
        assert not load_bag(db, first)
        owner.send(10483, integer(1, obj))
        assert harness.take(owner, 12749) == {1: obj, 2: 1}
        protected = game.spawn_bag_drop("local", first, 6001, 1)
        assert harness.take(owner, 11292)[1] == protected
        now += 3
        guest.send(10483, integer(1, protected))
        assert harness.take(guest, 12749) == {1: protected, 2: 1}
        assert db.execute("SELECT quantity FROM global_ground_drops").fetchall()[0][0] == 1


def test_public_pickup_keeps_the_physical_stack(tmp_path):
    """Preserve the object through restart, a full backpack and a failed delete."""
    scene = Scene(41, (0, 0, 0), instance=7)
    other = Scene(41, scene.spawn, instance=8)
    profile = BagProfile(1, {12: BagItem(5, False, pickup_bound=False)})
    path = tmp_path / "objects.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(BAG_SCHEMA)
        initialize_ground_drops(db)
        drop = place_ground_drop(db, 1, scene, 12, False, 2, scene.spawn, source_guid=99, public_at=100, expires_at=150)
        assert not load_ground_drops(db, 2, scene, now=99, public_profile=profile)
        assert not load_ground_drops(db, 2, scene, now=100)
        assert not load_ground_drops(db, 2, other, now=100, public_profile=profile)
        assert not load_ground_drops(db, 2, scene, now=150, public_profile=profile)
        assert add_items(db, 2, profile, 12, 1)
    with closing(sqlite3.connect(path)) as db:
        initialize_ground_drops(db)
        assert claim_ground_drop(db, 2, scene, scene.spawn, profile, drop.obj_id, public=True, now=100) is None
        assert load_ground_drops(db, 1, scene, now=100) == [drop]
        with db:
            db.execute("DELETE FROM global_bag")
            db.execute("""CREATE TRIGGER reject_cleanup BEFORE DELETE ON global_ground_drops
                          BEGIN SELECT RAISE(IGNORE); END""")
        with pytest.raises(sqlite3.IntegrityError), db:
            claim_ground_drop(db, 2, scene, scene.spawn, profile, drop.obj_id, public=True, now=101)
        assert not load_bag(db, 2)
        assert load_ground_drops(db, 1, scene, now=101) == [drop]
        with db:
            db.execute("DROP TRIGGER reject_cleanup")
            assert claim_ground_drop(db, 2, scene, scene.spawn, profile, drop.obj_id, public=True, now=102)
        assert load_bag(db, 2)[0].guid == 99


def test_restricted_items_stay_private():
    """Never infer public eligibility for bound, party, legacy or reclassified items."""
    scene = Scene(41, (0, 0, 0))
    profile = BagProfile(1, {12: BagItem(5, False, pickup_bound=False)})
    with closing(sqlite3.connect(":memory:")) as db:
        initialize_ground_drops(db)
        place_ground_drop(db, 1, scene, 12, True, 1, scene.spawn, public_at=0)
        place_ground_drop(db, 1, scene, 12, False, 1, scene.spawn, party_id=5, public_at=0)
        place_ground_drop(db, 1, scene, 12, False, 1, scene.spawn)
        assert not load_ground_drops(db, 2, scene, now=100, public_profile=profile)
        obj = place_ground_drop(db, 1, scene, 12, False, 1, scene.spawn, public_at=0)
        assert [x.obj_id for x in load_ground_drops(db, 2, scene, now=0, public_profile=profile)] == [obj.obj_id]
        bound = BagProfile(1, {12: BagItem(5, True, pickup_bound=True)})
        assert not load_ground_drops(db, 2, scene, now=100, public_profile=bound)


def test_defeat_opens_one_solo_drop(tmp_path):
    """Make timed victory loot visible to the second player at the exact deadline."""
    scene = Scene(41, (0, 0, 0), npcs=(SceneNpc(84301, 84305, (1, 0, 0), 1, 2),))
    combat = {
        "attacks": [
            {"profession": 1, "skill_id": 84302, "min_level": 1, "damage": 3, "radius": 2.5, "cooldown_ms": 1000}
        ],
        "targets": [
            {
                "scene_class": 41,
                "server_id": 84301,
                "hp": 2,
                "experience": 7,
                "shared_respawn_ms": 60000,
                "victory_drop": {"item_id": 6000, "quantity": 2},
            },
        ],
    }
    bag = BagProfile(1, {6000: BagItem(99, False, pickup_bound=False)})
    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"
    now = 1000

    def configured(world, *args, **kwargs):
        """Use shared scene visibility and a controlled world clock."""
        world.settings.game.pickup_protection_seconds = 3
        world.clock = lambda: now
        return GlobalGameServer(world, *args, scene_players=True, **kwargs)

    def receive(client, message):
        """Read a requested packet among combat and scene updates."""
        while (packet := client.receive()) is not None:
            if packet[0] == message:
                return dict(scalar_fields(packet[1]))
            if packet[0] == 1:
                client.send(2)
        pytest.fail("Disconnected before the expected ground update")

    with (
        harness.serve(
            scene, game_factory=configured, bag=bag, combat=combat, starting_stats=fixture.LAB_STARTING_STATS
        ) as (web, game),
        harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as owner,
        harness.connect(game, harness.ticket(web, fixture.OTHER_KEY)[1]) as guest,
        closing(web.connect()) as db,
    ):
        for client, name in [(owner, "LootOwner"), (guest, "LootGuest")]:
            harness.take(client, 10003)
            role = harness.create(client, name)
            harness.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            receive(client, 11606)
        receive(owner, 12507)
        owner.send(12890, integer(1, 84302) + integer(2, 84301))
        obj = receive(owner, 11292)[1]
        guest.send(10483, integer(1, obj))
        assert receive(guest, 12749) == {1: obj, 2: 1}
        now += 3
        assert receive(guest, 11292)[1] == obj
        guest.send(10483, integer(1, obj))
        assert receive(guest, 12749) == {1: obj, 2: 0}
        assert load_bag(db, role)[0].quantity == 2
