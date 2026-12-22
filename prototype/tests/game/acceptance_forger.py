"""Exercise the mounted Forger purchase and an insufficient-funds refusal."""

import math
import struct

import test_global_game as fixture
import test_tcp_instance_signal as party_fixture
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer, scalar_fields

from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance


def test_mounted_forger_purchase_and_refusal(tmp_path):
    """Buy once, reject the same order with insufficient funds and restore both characters."""
    profile = load_profile()
    _, _, _, options = profile
    scene = next(scene for scene in options["extra_scenes"] if scene.class_id == 592)
    forger = next(npc for npc in scene.npcs if npc.data_id == 22505)
    assert scene.accepts_entry_position(forger.position, scene.ground_profile)
    assert not options.get("recharge_catalog") and not options.get("test_recharges")
    accounts = {"local": fixture.TEST_KEY}
    database = tmp_path / "forger.sqlite3"
    case = party_fixture.TcpInstanceSignalTest()
    order = fixture.example_body(12131, "forger_purchase")
    item_id = 96568

    def state(web, game, role):
        """Read the wallet and every backpack slot in one snapshot."""
        with web.transaction() as db:
            balance = wallet_balance(db, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN])
            return balance, load_bag(db, role)

    def items(packets):
        """Decode the purchased item from ordinary backpack updates."""
        for number, body in packets:
            if number == 10408:
                fields = dict(scalar_fields(body))
                if isinstance(fields.get(3), bytes):
                    item = dict(scalar_fields(fields[3]))
                    if item.get(1) == item_id:
                        yield item

    def balances(packets):
        """Extract silver snapshots from Stats updates."""
        return [
            fields[10] for number, body in packets if number == 12432 and 10 in (fields := dict(scalar_fields(body)))
        ]

    def acknowledge(client, role):
        """Select the saved role next to the configured NPC and acknowledge the map."""
        case.take(client, 10003)
        client.send(11271, integer(1, role))
        assert case.wait_fields(client, 12354) == {1: 0, 2: role}
        loaded = case.wait_fields(client, 10954)
        assert (loaded[1], loaded[2]) == (scene.class_id, scene.instance)
        location = tuple(struct.unpack("<f", loaded[k])[0] for k in (6, 7, 8))
        assert math.dist(location, forger.position) <= 5
        case.wait_fields(client, 12507)
        client.send(10276, integer(1, 1))
        packets = case.replies(client)
        npcs = [dict(scalar_fields(dict(scalar_fields(body))[1])) for number, body in packets if number == 10870]
        assert any(npc[1] == forger.server_id and npc[2] == forger.data_id for npc in npcs)
        return packets

    with serve_profile(profile, database, accounts) as (web, game):
        buyer, low_balance = (
            game.create_role("local", name, {2: 0, 3: 9, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for name in ("ForgeBuyer", "ForgeLowBalance")
        )
        for role in (buyer, low_balance):
            assert (
                game.save_position("local", role, forger.position, scene=scene, ground_profile=scene.ground_profile)
                is not None
            )
        assert game.grant_item("local", low_balance, item_id, 1)
        with web.transaction(write=True) as db:
            save_wallet_balance(db, low_balance, SILVER_COIN, 49)
        poor_before = state(web, game, low_balance)
        assert poor_before[0] == 49
        assert len([stack for stack in poor_before[1].values() if stack.item_id == item_id]) == 1

        before = state(web, game, buyer)
        assert before[0] == 200000
        assert not any(stack.item_id == item_id for stack in before[1].values())
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            assert 200000 in balances(acknowledge(client, buyer))
            client.send(12131, order)
            purchased = case.replies(client)
            (item,) = tuple(items(purchased))
            assert item[3] == item[4] == 1
            assert balances(purchased) == [199950]
        expected = state(web, game, buyer)
        assert expected[0] == 199950
        assert len(expected[1]) == len(before[1]) + 1
        assert all(expected[1][slot] == stack for slot, stack in before[1].items())
        assert [
            (stack.guid, stack.quantity, stack.bound) for stack in expected[1].values() if stack.item_id == item_id
        ] == [(item[2], 1, True)]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            assert 49 in balances(acknowledge(client, low_balance))
            client.send(12131, order)
            refused = case.replies(client)
            assert not tuple(items(refused)) and not balances(refused)
            assert state(web, game, low_balance) == poor_before
        assert state(web, game, buyer) == expected

    with serve_profile(profile, database, accounts) as (web, game):
        for role, snapshot in ((buyer, expected), (low_balance, poor_before)):
            assert state(web, game, role) == snapshot
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                packets = acknowledge(client, role)
                assert snapshot[0] in balances(packets)
                (saved_item,) = tuple(items(packets))
                (stack,) = (stack for stack in snapshot[1].values() if stack.item_id == item_id)
                assert (saved_item[2], saved_item[3], saved_item[4]) == (stack.guid, int(stack.bound), stack.quantity)
            assert state(web, game, role) == snapshot
