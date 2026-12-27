"""Exercise the configured auctions and player market on a disposable acceptance database."""

from contextlib import contextmanager
from functools import partial

import test_global_game as fixture
from acceptance_profile import game_ticket, load_profile, serve_profile
from loopback_client import integer, pending_packets, text
from protocol.fixture_fields import scalar_fields

from pwm.game import global_auction as auction
from pwm.game import global_market as market
from pwm.game.global_inventory import load_bag
from pwm.game.global_mail import inbox
from pwm.game.global_shop import BOUND_INGOTS, SILVER_COIN, YUANBAO, wallet_balance
from pwm.protocol import global_market_wire as market_wire


def exchange(client, command, payload=b""):
    """Collect committed responses ordered before the next heartbeat acknowledgement.

    Args:
        client: Connected loopback client for a synthetic account.
        command: Requested operation.
        payload: Encoded request.

    Returns:
        All application packets emitted before the acknowledgement.
    """
    if command != 1:
        client.send(command, payload)
    client.send(1)
    packets = []
    for number, body in pending_packets(client, "trade response"):
        if number == 2:
            return packets
        packets.append((number, body))


def rows(packets, command):
    """Extract matching packet bodies from a completed request.

    Args:
        packets: Responses in original delivery order.
        command: Response number.

    Returns:
        Decoded field mappings for matching packets.
    """
    return [dict(scalar_fields(body)) for number, body in packets if number == command]


@contextmanager
def enter(case, web, game, key, role, scene):
    """Select a stored role and acknowledge its configured market scene.

    Args:
        case: Loopback test fixture.
        web: Test world issuing synthetic login tickets.
        game: Configured TCP listener.
        key: Temporary key or login details for the test account.
        role: Character selected for this connection.
        scene: Configured scene expected at entry.

    Yields:
        Connected client and its initial scene packets.
    """
    with case.connect(game, game_ticket(web, key)[1]) as client:
        for number, _ in pending_packets(client, 10003):
            if number == 10003:
                break
        client.send(11271, integer(1, role))
        for number, body in pending_packets(client, 10954):
            if number == 12354:
                assert dict(scalar_fields(body))[1] == 0
            elif number == 10954:
                assert dict(scalar_fields(body))[1] == scene
                break
        yield client, exchange(client, 10276, integer(1, 1))


def balances(web, game, role):
    """Read the three settled virtual currencies for one role.

    Args:
        web: Test world sharing the saved database.
        game: Configured listener containing wallet defaults.
        role: Character whose wallet has changed.

    Returns:
        Silver, ordinary ingots and bound ingots respectively.
    """
    with web.transaction() as db:
        return tuple(
            wallet_balance(db, role, key, game.wallet_defaults[key]) for key in (SILVER_COIN, YUANBAO, BOUND_INGOTS)
        )


def bag_stack(web, role, item):
    """Return the unique stack of a selected synthetic trade good.

    Args:
        web: World containing the inventory.
        role: Character owning the item.
        item: Item template selected by the configured catalogue.

    Returns:
        The matching item stack.
    """
    with web.transaction() as db:
        (stack,) = [stack for stack in load_bag(db, role).values() if stack.item_id == item]
    return stack


def test_auction_and_market_trade_after_restart(tmp_path):
    """Retain listing prices, quantities, virtual funds and the market allowance across restart.

    Args:
        tmp_path: Isolated directory for the acceptance database.
    """
    check_auction_and_market_trade(tmp_path, bids=False)


def check_auction_and_market_trade(tmp_path, *, bids):
    """Run the same fixed-price sales with or without the additional bid ledger.

    Args:
        tmp_path: Isolated directory for the acceptance database.
        bids: Whether the integration profile must include test bids in both tabs.
    """
    profile = load_profile()
    files, _, primary, options = profile
    assert not options.get("test_recharges") and not options.get("recharge_catalog")
    case = fixture.GlobalGameTest()
    now = 1_798_000_000
    database = tmp_path / "trade.sqlite3"
    serve = partial(serve_profile, profile, database, fixture.ACCOUNTS, clock=lambda: now)
    with serve() as (web, game):
        assert game.auction.buyout_starting_balance is not None
        assert game.auction.max_lots == 1
        assert game.test_bid_credits == (100 if bids else None)
        assert game.test_guild_auction is bids
        assert game.test_recharges is None and not game.recharge_catalog
        assert game.market.catalog.approval_delay_seconds == 0
        scene = game.scenes[game.market.scene_class]
        (auction_item,) = game.auction.items
        (market_item,) = game.market.catalog.items
        appearance = {2: 0, 3: 9, 4: 17, 5: 23, 6: 31}
        seller = game.create_role("local", "TradeSeller", appearance, [42, 131])["id"]
        buyer = game.create_role("second", "TradeBuyer", appearance, [42, 131])["id"]
        for account, role in (("local", seller), ("second", buyer)):
            game.save_position(account, role, scene.spawn, scene=scene, ground_profile=scene.ground_profile)
        seller_start = balances(web, game, seller)
        buyer_start = balances(web, game, buyer)
        assert game.grant_item("local", seller, auction_item, 2)
        assert game.grant_item("local", seller, market_item, 2)
        auction_stack = bag_stack(web, seller, auction_item)
        market_stack = bag_stack(web, seller, market_item)
        base, price = game.auction.base_min, max(30, game.auction.buyout_min)
        unit = game.market.catalog.items[market_item].price_min
        quota = game.market.seller_quotas[seller]
        auction_fee = min(base * game.auction.fee_rate, game.auction.max_fee)
        market_fee = unit * 2 * game.market.catalog.silver_per_ingot * game.market.catalog.listing_tax // 100
        with enter(case, web, game, fixture.TEST_KEY, seller, scene.class_id) as (client, initial):
            assert rows(initial, market_wire.MY_MARKET_INFO)[0][6] == quota
            payload = integer(1, auction_stack.guid) + integer(2, base) + integer(3, price)
            (capacity,) = rows(exchange(client, auction.SELL, payload), auction.SYNC_QUOTA)
            assert capacity == {1: 1, 2: 1}
            assert game.grant_item("local", seller, auction_item, 1)
            exchange(client, 1)
            extra = bag_stack(web, seller, auction_item)
            assert not rows(
                exchange(client, auction.SELL, integer(1, extra.guid) + integer(2, base) + integer(3, price)),
                auction.SYNC_QUOTA,
            )
            assert bag_stack(web, seller, auction_item) == extra
            with web.transaction() as db:
                (listed,) = auction.owned_lots(db, seller)
                auction_guid = auction.LOT_GUID_BASE + listed["id"]
                assert (listed["quantity"], listed["buyout_price"]) == (2, price)
            assert (
                rows(exchange(client, market_wire.OPEN_MARKET, text(1, "Trade Supply")), market_wire.MY_MARKET_INFO)[0][
                    1
                ]
                == 1
            )
            packets = exchange(
                client,
                market_wire.RESERVE_MARKET_ITEM,
                integer(1, market_stack.guid) + integer(2, unit) + integer(3, 2),
            )
            assert rows(packets, market_wire.MY_MARKET_INFO)
            with web.transaction() as db:
                stall = market.market_for_owner(db, seller)
                (offer,) = market.load_lots(db, stall.id)
                assert (offer.unit_price, offer.quantity, stall.quota) == (unit, 2, quota)
            assert balances(web, game, seller) == (seller_start[0] - auction_fee - market_fee, *seller_start[1:])

        with enter(case, web, game, fixture.OTHER_KEY, buyer, scene.class_id) as (client, _):
            assert not rows(
                exchange(client, market_wire.OPEN_MARKET, text(1, "Trade Visitor")), market_wire.MY_MARKET_INFO
            )
            look = integer(1, 0) + integer(2, auction.BIDDING_VIEW) + integer(4, 100)
            (page,) = rows(exchange(client, auction.LOOK, look), auction.LOOK_RESULT)
            listing = dict(scalar_fields(page[18]))
            assert (listing[1], listing[7], dict(scalar_fields(listing[4]))[4]) == (auction_guid, price, 2)
            quote = (
                integer(1, auction.WORLD_TYPE) + integer(2, auction_guid) + integer(3, price) + integer(5, auction_item)
            )
            assert rows(exchange(client, auction.BUY, quote), auction.BUY_RESULT) == [{1: auction_guid}]
            assert rows(exchange(client, auction.BUY, quote), auction.BUY_RESULT) == [{1: auction_guid}]
            (public,) = rows(exchange(client, market_wire.GET_MARKET, integer(1, seller)), market_wire.MARKET_INFO)
            listed = dict(scalar_fields(public[9]))
            assert listed[1] == unit and dict(scalar_fields(listed[2]))[4] == 2
            purchase = integer(1, stall.id) + integer(2, offer.guid) + integer(3, 2)
            assert rows(exchange(client, market_wire.BUY_MARKET_ITEM, purchase), market_wire.MARKET_INFO)
            assert not rows(exchange(client, market_wire.BUY_MARKET_ITEM, purchase), market_wire.MARKET_INFO)
            assert balances(web, game, buyer) == (buyer_start[0], buyer_start[1] - price - 2 * unit, buyer_start[2])
        remaining = quota - offer.quota
        payout = 2 * unit - 2 * unit * game.market.catalog.deal_tax // 100
        with web.transaction() as db:
            assert market.market_for_owner(db, seller).quota == remaining
            assert not market.load_lots(db, stall.id)
            (deal,) = market.load_deals(db, stall.id)
            assert (deal.total, deal.quantity, deal.approved_at) == (2 * unit, 2, now)
            (sale,) = auction.sale_history(db, buyer)
            assert (sale["price"], sale["quantity"]) == (price, 2)
            buyer_letters = [mail for mail in inbox(db, buyer, now) if mail.item_id in (auction_item, market_item)]
            (seller_letter,) = [mail for mail in inbox(db, seller, now) if mail.bound_ingots == payout]
            assert sorted((mail.item_id, mail.quantity) for mail in buyer_letters) == sorted(
                [(auction_item, 2), (market_item, 2)]
            )

    now += 1
    with serve() as (web, game):
        with enter(case, web, game, fixture.OTHER_KEY, buyer, scene.class_id) as (client, initial):
            assert {letter[1] for letter in rows(initial, 10041)}.issuperset(mail.guid for mail in buyer_letters)
            for mail in buyer_letters:
                claim = integer(1, 1) + integer(2, mail.guid)
                assert rows(exchange(client, 10210, claim), 10041)[0][19] == 1
                assert not rows(exchange(client, 10210, claim), 10041)
                assert bag_stack(web, buyer, mail.item_id).quantity == 2
            assert balances(web, game, buyer) == (buyer_start[0], buyer_start[1] - price - 2 * unit, buyer_start[2])
        with enter(case, web, game, fixture.TEST_KEY, seller, scene.class_id) as (client, initial):
            assert rows(initial, market_wire.MY_MARKET_INFO)[0][5] == quota - remaining
            claim = integer(1, 1) + integer(2, seller_letter.guid)
            assert rows(exchange(client, 10210, claim), 10041)[0][19] == 1
            assert not rows(exchange(client, 10210, claim), 10041)
            assert balances(web, game, seller) == (
                seller_start[0] - auction_fee - market_fee,
                seller_start[1] + price,
                seller_start[2] + payout,
            )
            assert (
                rows(
                    exchange(client, market_wire.CLOSE_MARKET, fixture.example_body(11426, "close_stall")),
                    market_wire.MY_MARKET_INFO,
                )[0][1]
                == 0
            )
            assert (
                rows(exchange(client, market_wire.OPEN_MARKET, text(1, "Trade Reopen")), market_wire.MY_MARKET_INFO)[0][
                    5
                ]
                == quota - remaining
            )
            extra = bag_stack(web, seller, auction_item)
            (capacity,) = rows(
                exchange(client, auction.SELL, integer(1, extra.guid) + integer(2, base) + integer(3, price)),
                auction.SYNC_QUOTA,
            )
            assert capacity == {1: 1, 2: 1}
            with web.transaction() as db:
                (listed,) = auction.owned_lots(db, seller)
                cancelled_guid = auction.LOT_GUID_BASE + listed["id"]
            (letter,) = rows(exchange(client, auction.CANCEL, integer(1, cancelled_guid)), 10041)
            assert dict(scalar_fields(letter[16]))[4] == 1
            assert not rows(exchange(client, auction.CANCEL, integer(1, cancelled_guid)), 10041)
            claim = integer(1, 1) + integer(2, letter[1])
            assert rows(exchange(client, 10210, claim), 10041)[0][19] == 1
            restored = bag_stack(web, seller, auction_item)
            assert restored.quantity == 1
            (capacity,) = rows(
                exchange(client, auction.SELL, integer(1, restored.guid) + integer(2, base) + integer(3, price)),
                auction.SYNC_QUOTA,
            )
            assert capacity == {1: 1, 2: 1}
            now += game.auction.presentation_seconds
            packets = exchange(client, auction.ASK_SELL_LIST, integer(1, 0))
            assert rows(packets, auction.SYNC_QUOTA) == [{1: 0, 2: 1}]
            (letter,) = rows(packets, 10041)
            assert dict(scalar_fields(letter[16]))[4] == 1
            assert not rows(exchange(client, auction.ASK_SELL_LIST, integer(1, 0)), 10041)
            claim = integer(1, 1) + integer(2, letter[1])
            assert rows(exchange(client, 10210, claim), 10041)[0][19] == 1
            assert bag_stack(web, seller, auction_item).quantity == 1
            assert game.grant_item("local", seller, market_item, 1)
            exchange(client, 1)
            stock = bag_stack(web, seller, market_item)
            assert rows(
                exchange(
                    client, market_wire.RESERVE_MARKET_ITEM, integer(1, stock.guid) + integer(2, unit) + integer(3, 1)
                ),
                market_wire.MY_MARKET_INFO,
            )
            with web.transaction() as db:
                reopened = market.market_for_owner(db, seller)
                (reserved,) = market.load_lots(db, reopened.id)
            (letter,) = rows(exchange(client, market_wire.RETURN_MARKET_ITEM, integer(1, reserved.guid)), 10041)
            assert dict(scalar_fields(letter[16]))[4] == 1
            assert not rows(exchange(client, market_wire.RETURN_MARKET_ITEM, integer(1, reserved.guid)), 10041)
            claim = integer(1, 1) + integer(2, letter[1])
            assert rows(exchange(client, 10210, claim), 10041)[0][19] == 1
            assert bag_stack(web, seller, market_item).quantity == 1
            withdrawal_fee = unit * game.market.catalog.silver_per_ingot * game.market.catalog.listing_tax // 100
            assert balances(web, game, seller) == (
                seller_start[0] - 3 * auction_fee - market_fee - withdrawal_fee,
                seller_start[1] + price,
                seller_start[2] + payout,
            )
        with web.transaction() as db:
            assert market.market_for_owner(db, seller).quota == remaining
            assert auction.sale_history(db, buyer) == [sale]
            assert market.load_deals(db, stall.id) == [deal]
        print(f"Auction buyout and market sale retained: price={price}/{unit}, units=2, quota={remaining}/{quota}")
