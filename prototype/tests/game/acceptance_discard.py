"""Prepare a bound and unbound Discard comparison in a disposable world."""

import json
import sqlite3

import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_trade import enter, exchange, rows
from protocol.fixture_fields import integer, scalar_fields

from pwm.config.world import load_object
from pwm.db import roles
from pwm.game.global_ground_items import DROP_ITEM_INFO
from pwm.game.global_inventory import DISCARD_ITEM, UPDATE_ITEM, load_bag
from pwm.game.global_item_data import read_selected_rows

QUANTITIES = {85: 1, 1021: 2, 1105: 1, 6000: 2, 300120: 3}
CHEST = 300120
SOURCE = {
    "85": {"CanThrow": "1", "BindType": "1", "MaxStackSize": "1"},
    "1021": {"CanThrow": "0", "BindType": "1", "MaxStackSize": "99"},
    "1105": {"CanThrow": "1", "BindType": "1", "MaxStackSize": "99"},
    "6000": {"CanThrow": "0", "BindType": "1", "MaxStackSize": "9999"},
    "300120": {"CanThrow": "1", "BindType": "0", "MaxStackSize": "999"},
}


def add_unbound_chest(bag, bag_data):
    """Add the unbound control only after matching the five client item rows.

    Args:
        bag: Editable lab inventory definition without the control chest.
        bag_data: Mounted item tables containing the discard and binding flags.
    """
    assert read_selected_rows(bag_data, "CommonItem", ("CanThrow", "BindType", "MaxStackSize"), SOURCE) == SOURCE
    assert str(CHEST) not in bag["items"]
    bag["items"][str(CHEST)] = {"bound": False, "discardable": True}


def prepare_profile(tmp_path):
    """Check CDN item flags and add the unbound control to a private selection.

    Args:
        tmp_path: Directory for the derived inventory selection.

    Returns:
        Validated acceptance profile and the path to its inventory override.
    """
    files, args, _, _ = load_profile()
    assert files.model.game.discard is None
    bag = load_object(args.game_bag, "--game-bag", encoding="utf-8-sig")
    add_unbound_chest(bag, args.game_bag_data)
    bag_path = tmp_path / "discard-bag.json"
    bag_path.write_text(json.dumps(bag, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return load_profile(argv=("--game-bag", str(bag_path))), bag_path


def test_prepare_discard_role(tmp_path):
    """Preserve the Bag comparison and verify its unbound stack on a separate copy.

    Args:
        tmp_path: Directory for the reusable control and its disposable probe.
    """
    profile, bag_path = prepare_profile(tmp_path)
    ready = tmp_path / "discard.sqlite3"
    probe = tmp_path / "discard-probe.sqlite3"
    case = fixture.GlobalGameTest()
    with serve_profile(profile, ready, fixture.ACCOUNTS) as (web, game):
        assert not game.recharge_catalog and game.test_recharges is None
        role = game.create_role("local", "DiscardReady", {2: 0, 3: 9, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with web.transaction(write=True) as db:
            roles.save_stats(db, role, level=55)
        for item, quantity in QUANTITIES.items():
            assert game.grant_item("local", role, item, quantity)
        with web.transaction() as db:
            before = {stack.item_id: (slot, stack) for slot, stack in load_bag(db, role).items()}
            assert {item: (stack.bound, stack.quantity) for item, (_, stack) in before.items()} == {
                item: (item != CHEST, quantity) for item, quantity in QUANTITIES.items()
            }
    with sqlite3.connect(ready.resolve().as_uri() + "?mode=ro", uri=True) as source, sqlite3.connect(probe) as target:
        source.backup(target)

    slot, stack = before.pop(CHEST)
    with serve_profile(profile, probe, fixture.ACCOUNTS) as (web, game):
        with enter(case, web, game, fixture.TEST_KEY, role, 592) as (client, initial):
            assert rows(exchange(client, 10792), 10289) == [{1: 0}]
            (shown,) = [row for row in rows(initial, UPDATE_ITEM) if (row[1], row[2]) == (0, slot)]
            assert dict(scalar_fields(shown[3])) == {1: CHEST, 2: stack.guid, 3: 0, 4: stack.quantity}
            payload = integer(1, stack.guid)
            changes = exchange(client, DISCARD_ITEM, payload)
            (empty,) = rows(changes, UPDATE_ITEM)
            assert (empty[1], empty[2]) == (0, slot)
            assert dict(scalar_fields(empty[3])) == {1: 2**64 - 1, 2: 0, 3: 0, 4: 0}
            assert not rows(changes, DROP_ITEM_INFO)
            assert not rows(exchange(client, DISCARD_ITEM, payload), UPDATE_ITEM)
        with web.transaction() as db:
            assert {stack.item_id: (slot, stack) for slot, stack in load_bag(db, role).items()} == before
            assert db.connection().exec_driver_sql("SELECT COUNT(*) FROM global_ground_drops").scalar_one() == 0
    print(
        f"DiscardReady account=local role={role} scene=592 unbound={CHEST}×{stack.quantity} database={ready} bag={bag_path}"
    )
