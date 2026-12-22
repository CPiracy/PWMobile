"""Exercise the optional stone shops with separately prepared senior roles."""

from collections import Counter
from functools import partial

import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_trade import enter, exchange, rows
from loopback_client import integer

from pwm.db.roles import owned_role, save_stats
from pwm.game.global_exchange import EXCHANGE_BUY, EXCHANGE_COUNT
from pwm.game.global_inventory import SORT_BAG, load_bag
from pwm.game.global_shop import BOUNTY_ORDERS, HONOR_COIN, WALLET_FIELDS, wallet_balance

CASES = (
    ("local", fixture.TEST_KEY, "HonorStoneBuyer", 8, 2000, HONOR_COIN, 27, 736, 100, 4, 41),
    ("second", fixture.OTHER_KEY, "BountyStoneBuyer", 102, 2033, BOUNTY_ORDERS, 55, 1257, 200, 8, 4),
)


def test_mounted_stone_exchanges_for_prepared_roles(tmp_path):
    """Fund both currencies using existing item consumption and retain daily quotas.

    Args:
        tmp_path: Disposable directory for the senior role test database.
    """
    profile = load_profile()
    database = tmp_path / "stones.sqlite3"
    now = 1_798_000_000
    serve = partial(serve_profile, profile, database, fixture.ACCOUNTS, clock=lambda: now)
    case = fixture.GlobalGameTest()
    roles = {}
    for phase in ("first", "restart", "next_day"):
        if phase == "next_day":
            now += 86_400
        with serve() as (web, game):
            assert not game.recharge_catalog and game.test_recharges is None
            for account, key, name, offer_id, item, currency, level, source, credit, category, units in CASES:
                offer = game.exchange.offers[offer_id]
                assert (offer.item_id, offer.currency, offer.min_level, offer.bound) == (item, currency, level, True)
                source_item = game.bag.items[source]
                assert source_item.wallet_credit == (currency, credit)
                assert source_item.can_batch_use and source_item.auto_use_category == category
                total = units * credit
                initial_count = offer.daily_limit
                assert offer.max_purchase == initial_count
                assert total >= (initial_count + 1) * offer.price

                def verify_state(balance, quantity):
                    """Check both virtual currency wallets and the complete backpack.

                    Args:
                        balance: Expected balance of this exchange's currency.
                        quantity: Expected number of bound stones.
                    """
                    with web.transaction() as db:
                        other = BOUNTY_ORDERS if currency == HONOR_COIN else HONOR_COIN
                        assert wallet_balance(db, role, other, 0) == 0
                        assert wallet_balance(db, role, currency, 0) == balance
                        inventory = Counter()
                        for stack in load_bag(db, role).values():
                            assert stack.bound
                            inventory[stack.item_id] += stack.quantity
                        assert inventory == ({item: quantity} if quantity else {})

                def buy(client, count):
                    """Submit one exchange order and collect its committed responses.

                    Args:
                        client: Active synthetic game connection.
                        count: Number of exchange units requested.

                    Returns:
                        Ordered response packets.
                    """
                    return exchange(client, EXCHANGE_BUY, integer(1, offer_id) + integer(2, count))

                if phase == "first":
                    created = game.create_role(account, name, {2: 0, 3: 9, 4: 17, 5: 23, 6: 31}, [42, 131])
                    role, scene = roles[account] = created["id"], created["scene_class"]
                    with web.transaction(write=True) as db:
                        save_stats(db, role, level=level)
                    assert game.grant_item(account, role, source, units)
                    with enter(case, web, game, key, role, scene) as (client, initial):
                        payload = integer(1, 0) + integer(2, 1) + integer(3, category) + integer(4, 0)
                        response = exchange(client, SORT_BAG, payload)
                        assert any(fields.get(WALLET_FIELDS[currency]) == total for fields in rows(response, 12432))
                        verify_state(total, 0)
                    with web.transaction(write=True) as db:
                        save_stats(db, role, level=level - 1)
                    with enter(case, web, game, key, role, scene) as (client, initial):
                        assert buy(client, 1) == []
                        verify_state(total, 0)
                    with web.transaction(write=True) as db:
                        save_stats(db, role, level=level)
                else:
                    role, scene = roles[account]

                previous_count = initial_count if phase == "restart" else 0
                before_quantity = 0 if phase == "first" else initial_count
                before_balance = total - before_quantity * offer.price
                with enter(case, web, game, key, role, scene) as (client, initial):
                    with web.transaction() as db:
                        assert owned_role(db, account, role)["level"] == level
                    counts = {row[2]: row[3] for row in rows(initial, EXCHANGE_COUNT)}
                    assert counts[offer_id] == previous_count
                    verify_state(before_balance, before_quantity)

                    count = initial_count if phase == "first" else 1
                    response = buy(client, count)
                    if phase == "restart":
                        assert response == []
                        verify_state(before_balance, before_quantity)
                        continue

                    after_balance = before_balance - count * offer.price
                    after_quantity = before_quantity + count
                    assert rows(response, 12432) == [{1: role, WALLET_FIELDS[currency]: after_balance}]
                    assert rows(response, EXCHANGE_COUNT) == [{1: 0, 2: offer_id, 3: count}]
                    verify_state(after_balance, after_quantity)
                    if phase == "first":
                        assert buy(client, 1) == []
                        verify_state(after_balance, after_quantity)
    print("Honor and Bounty shops passed their level boundaries, separate wallets, restart and next-day purchase")
