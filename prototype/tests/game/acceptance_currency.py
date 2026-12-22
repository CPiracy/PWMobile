"""Exercise the selected profile's virtual exchanges with commercial checkout disabled."""

from functools import partial

import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_trade import exchange, rows
from loopback_client import integer, pending_packets
from protocol.fixture_fields import scalar_fields

from pwm.game import global_currency_exchange as coins
from pwm.game import lab_test_recharges as recharge
from pwm.game.global_game import (
    CENTRE_NOTICE,
    DAILY_LIMITED_GIFT_LEVEL_LIMIT,
    EXCHANGE_TARGET_FIELDS,
    OPEN_CURRENCY_EXCHANGE,
    OPEN_ZHIBO,
    RECHARGE_CATALOG_REQUEST,
    RECHARGE_CATALOG_VISIBILITY,
    SYNC_ATTRIBUTES,
    SYNC_RECHARGE_DATA,
)
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import (
    BOUND_INGOTS,
    GOLD_COIN,
    SILVER_COIN,
    SILVER_INGOTS,
    WALLET_FIELDS,
    YUANBAO,
    wallet_balance,
)

CURRENCIES = (SILVER_COIN, GOLD_COIN, YUANBAO, SILVER_INGOTS, BOUND_INGOTS)
PAIR_ORDER = (
    (YUANBAO, GOLD_COIN),
    (YUANBAO, SILVER_INGOTS),
    (YUANBAO, SILVER_COIN),
    (GOLD_COIN, SILVER_COIN),
    (SILVER_INGOTS, SILVER_COIN),
)


def test_virtual_currency_routes_and_disabled_recharge_after_restart(tmp_path):
    """Check all three exchange targets, virtual balances, refusals and paid gates.

    Args:
        tmp_path: Isolated directory for the world database.
    """
    profile = load_profile()
    _, _, _, options = profile
    assert not options.get("test_recharges") and not options.get("recharge_catalog")
    database = tmp_path / "currency.sqlite3"
    serve = partial(serve_profile, profile, database, fixture.ACCOUNTS, clock=lambda: 1_798_000_000)
    case = fixture.GlobalGameTest()
    role = expected = None
    for restored in (False, True):
        with serve() as (web, game):
            assert game.test_recharges is None and not game.recharge_catalog
            rates = game.currency_exchange.rates
            assert set(rates) == set(PAIR_ORDER)
            if not restored:
                job, sex = min(options["creation_models"])
                appearance = {2: sex, 3: job, 4: 17, 5: 23, 6: 31}
                role = game.create_role("local", "CurrencyReader", appearance, [42, 131])["id"]
                expected = {currency: game.wallet_defaults[currency] for currency in CURRENCIES}

            def state():
                """Read persistent balances and possessions in the disposable world."""
                with web.transaction() as db:
                    balances = {
                        currency: wallet_balance(db, role, currency, game.wallet_defaults[currency])
                        for currency in CURRENCIES
                    }
                    return balances, load_bag(db, role)

            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                client.send(11271, integer(1, role))
                entry = []
                for number, body in pending_packets(client, 10954):
                    entry.append((number, body))
                    if number == 10954:
                        assert dict(scalar_fields(body))[5] == role
                        break
                initial = exchange(client, 10276, integer(1, 1))
                configs = rows(entry + initial, 12035)
                assert configs
                for cfg in configs:
                    assert cfg[OPEN_CURRENCY_EXCHANGE] == 1
                    assert all(cfg[field] == 1 for field in EXCHANGE_TARGET_FIELDS.values())
                    assert cfg[OPEN_ZHIBO] == 0
                    assert cfg[DAILY_LIMITED_GIFT_LEVEL_LIMIT] == 2**31 - 1
                assert not rows(entry + initial, SYNC_RECHARGE_DATA)
                wallet = {}
                for attributes in rows(initial, SYNC_ATTRIBUTES):
                    wallet.update(attributes)
                assert {currency: wallet[WALLET_FIELDS[currency]] for currency in CURRENCIES} == expected
                assert state()[0] == expected
                bag = state()[1]

                def order(source, target, amount, index):
                    """Build an exchange order with its correlation index."""
                    return b"".join(
                        integer(field, value) for field, value in enumerate((source, target, amount, index), 1)
                    )

                if not restored:
                    for index, (source, target) in enumerate(PAIR_ORDER, 1):
                        amount = 1 if source == YUANBAO else expected[source]
                        assert amount > 0 and expected[source] >= amount
                        quote = order(source, target, amount, index)
                        rate, fee = rates[source, target]
                        expected[source] -= amount
                        expected[target] += amount * rate - fee
                        sequence = client.sequence
                        response = exchange(client, coins.REQUEST, quote)
                        assert rows(response, coins.RESULT) == [{1: 1, 2: index}]
                        assert rows(response, SYNC_ATTRIBUTES) == [
                            {1: role, WALLET_FIELDS[source]: expected[source], WALLET_FIELDS[target]: expected[target]}
                        ]
                        assert state() == (expected, bag)
                        next_sequence = client.sequence
                        client.sequence = sequence
                        client.send(coins.REQUEST, quote)
                        client.sequence = next_sequence
                        assert exchange(client, 1) == []
                        assert state() == (expected, bag)

                for index, (source, target, amount) in enumerate(
                    (
                        (YUANBAO, SILVER_COIN, 0),
                        (YUANBAO, SILVER_COIN, expected[YUANBAO] + 1),
                        (YUANBAO, SILVER_COIN, 2**64 - 1),
                        (SILVER_COIN, GOLD_COIN, 1),
                        (BOUND_INGOTS, SILVER_COIN, 1),
                        (YUANBAO, BOUND_INGOTS, 1),
                    ),
                    6,
                ):
                    response = exchange(client, coins.REQUEST, order(source, target, amount, index))
                    assert rows(response, coins.RESULT) == [{1: 0, 2: index}]
                    assert not rows(response, SYNC_ATTRIBUTES)
                    assert state() == (expected, bag)

                assert rows(exchange(client, RECHARGE_CATALOG_REQUEST), RECHARGE_CATALOG_VISIBILITY) == [{1: 0}]
                for item in (1, 8):
                    request = integer(1, 0) + integer(2, item) + integer(3, 1)
                    assert rows(exchange(client, recharge.RECHARGE_REQUEST, request), CENTRE_NOTICE) == [
                        {1: b"#{154533}"}
                    ]
                for kind in (3, 8):
                    request = integer(1, kind) + integer(2, 1) + integer(3, 1)
                    assert exchange(client, recharge.RECHARGE_REQUEST, request) == []
                assert exchange(client, 12163, integer(1, 1)) == []
                assert exchange(client, 11490, integer(1, 1) + integer(2, 1) + integer(3, 1)) == []
                assert state() == (expected, bag)
    print(f"Retained {expected} across restart with recharge disabled")
