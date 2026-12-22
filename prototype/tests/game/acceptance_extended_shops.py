"""Exercise the additive virtual Time Store and Pavilion integration catalog."""

from collections import Counter
from functools import partial

import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_trade import exchange, rows
from loopback_client import integer, pending_packets
from protocol.fixture_fields import scalar_fields

from pwm.game import global_common_limit_shop as pavilion
from pwm.game import global_limit_shop as timed
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import BOUND_INGOTS, ZHENBAO_COIN, wallet_balance


def remaining(packets, command, index_field, quota_field):
    """Read the parallel offer identifiers and quotas from a catalogue snapshot.

    Args:
        packets: Responses in their original order.
        command: Catalogue message number.
        index_field: Column identifying the offers.
        quota_field: Column containing the remaining purchase allowance.

    Returns:
        Remaining quota keyed by offer index.
    """
    (body,) = [body for number, body in packets if number == command]
    fields = list(scalar_fields(body))
    return dict(
        zip(
            (value for tag, value in fields if tag == index_field),
            (value for tag, value in fields if tag == quota_field),
            strict=True,
        )
    )


def test_additive_timed_and_pavilion_catalogues_after_restart(tmp_path):
    """Purchase the independently configured virtual shop offers once across restart.

    Args:
        tmp_path: Disposable directory for the isolated world.
    """
    profile = load_profile()
    database = tmp_path / "extended-shops.sqlite3"
    now = 1_798_000_000
    serve = partial(serve_profile, profile, database, fixture.ACCOUNTS, clock=lambda: now)
    case = fixture.GlobalGameTest()
    role = None
    purchased = Counter()
    expected = None
    for restored in (False, True):
        with serve() as (web, game):
            assert not game.recharge_catalog and game.test_recharges is None
            daily = {
                index: offer
                for index, offer in game.limit_shop.offers.items()
                if offer.shop_type in timed.TIMED_SHOP_TYPES
            }
            assert {offer.shop_type for offer in daily.values()} == set(timed.TIMED_SHOP_TYPES)
            ((pavilion_index, offer),) = [
                (index, offer)
                for index, offer in game.common_limit_shop.offers.items()
                if offer.shop_type == pavilion.PAVILION_SHOP_TYPE
            ]
            assert offer.currency == ZHENBAO_COIN
            if role is None:
                role = game.create_role("local", "ExtendedShopBuyer", {2: 0, 3: 9, 4: 17, 5: 23, 6: 31}, [42, 131])[
                    "id"
                ]
                expected = {key: game.wallet_defaults[key] for key in (BOUND_INGOTS, ZHENBAO_COIN)}

            def verify_state():
                """Check the committed virtual wallet and backpack together."""
                with web.transaction() as db:
                    assert {
                        key: wallet_balance(db, role, key, game.wallet_defaults[key]) for key in expected
                    } == expected
                    items = Counter()
                    for stack in load_bag(db, role).values():
                        items[stack.item_id] += stack.quantity
                    assert items == purchased

            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                client.send(11271, integer(1, role))
                entry = []
                for number, body in pending_packets(client, 10954):
                    entry.append((number, body))
                    if number == 10954:
                        assert dict(scalar_fields(body))[5] == role
                        break
                assert rows(entry, 12354) == [{1: 0, 2: role}]
                (config,) = rows(entry, 12035)
                assert config[pavilion.OPEN_PAVILION_FIELD] == 1
                assert config[1597] == 2**31 - 1
                initial = exchange(client, 10276, integer(1, 1))
                quotas = remaining(initial, timed.SYNC, 9, 7)
                assert rows(initial, timed.HOURGLASS_SYNC) == [{1: 0, 6: 1}]
                assert {index: quotas[index] for index in daily} == {
                    index: 0 if restored else offer.limit for index, offer in daily.items()
                }
                request = integer(1, pavilion.PAVILION_SHOP_TYPE)
                snapshot = exchange(client, pavilion.REQUEST_COMMON_LIMIT_SHOP, request)
                assert remaining(snapshot, pavilion.SYNC_COMMON_LIMIT_SHOP, 7, 6) == {
                    pavilion_index: 0 if restored else offer.limit
                }
                verify_state()

                for index, row in daily.items():
                    assert row.limit == 1
                    order = b"".join(
                        integer(tag, value)
                        for tag, value in enumerate((game.limit_shop.version, index, 1, timed.ONLY_BOUND), 1)
                    )
                    if not restored:
                        response = exchange(client, timed.BUY, order)
                        expected[BOUND_INGOTS] -= row.discount
                        purchased[row.item_id] += row.stack
                        assert remaining(response, timed.SYNC, 9, 7)[index] == 0
                        verify_state()
                    assert exchange(client, timed.BUY, order) == []
                    verify_state()

                assert offer.limit == 1
                order = integer(1, pavilion_index) + integer(2, 1) + integer(3, offer.price)
                if not restored:
                    response = exchange(client, pavilion.BUY_COMMON_LIMIT_SHOP, order)
                    expected[ZHENBAO_COIN] -= offer.price
                    purchased[offer.item_id] += 1
                    assert remaining(response, pavilion.SYNC_COMMON_LIMIT_SHOP, 7, 6) == {pavilion_index: 0}
                    verify_state()
                assert exchange(client, pavilion.BUY_COMMON_LIMIT_SHOP, order) == []
                verify_state()
    print(f"Time Store and Pavilion purchase totals retained across restart: {dict(purchased)}, wallets={expected}")
