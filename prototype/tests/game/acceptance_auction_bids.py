"""Exercise native guild and world bids together with the configured buyout catalogue."""

from functools import partial

import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_trade import bag_stack, balances, check_auction_and_market_trade, enter, exchange, rows
from loopback_client import integer
from protocol.fixture_fields import scalar_fields
from test_local_world import request

from pwm.game import global_auction as auction
from pwm.game import local_auction_bid as ledger
from pwm.game.global_inventory import MAX_BAG_GUID, load_bag
from pwm.game.global_shop import wallet_balance


def test_buyout_with_both_bid_tabs(tmp_path):
    """Verify ordinary auction purchases and stalls with both bidding views enabled.

    Args:
        tmp_path: Directory for independent sale and delivery state.
    """
    check_auction_and_market_trade(tmp_path, bids=True)


def test_mounted_auction_bids(tmp_path):
    """Check admission, outbidding, restart, delivery and replay in both auction tabs.

    Only guild membership and the initial lots use the local setup interface.
    All bids, refreshes and history requests come from the game connection.

    Args:
        tmp_path: Private database directory for the three synthetic accounts.
    """
    profile = load_profile()
    options = profile[-1]
    assert options.get("test_bid_credits") == 100
    assert options.get("test_guild_auction") and options.get("test_guild_auction_membership_24h")
    assert not options.get("test_recharges") and not options.get("recharge_catalog")
    accounts = fixture.ACCOUNTS | {"third": "third-trade-synthetic-acceptance-account"}
    case = fixture.GlobalGameTest()
    joined = 1_798_000_000
    now = joined
    serve = partial(serve_profile, profile, tmp_path / "bids.sqlite3", accounts, clock=lambda: now)
    world, guild = auction.WORLD_TYPE, auction.GUILD_WAR_ACTIVITY

    def post(token, path, **body):
        """Check a local setup request and return its committed result."""
        status, result = request(web.server_port, "POST", path, token, body)
        assert status == 200, (path, result)
        return result

    def holdings():
        """Return synthetic credits and item quantities without changing the wallets."""
        with web.transaction() as db:
            return [
                (
                    wallet_balance(db, role, ledger.BID_CREDIT_CURRENCY, game.test_bid_credits),
                    sum(stack.quantity for stack in load_bag(db, role).values() if stack.item_id == item),
                )
                for role in participants
            ]

    def bid(client, kind, guid, price):
        """Bid the original list price against the selected item and auction type."""
        body = b"".join(integer(field, value) for field, value in enumerate((kind, guid, price, 0, item), 1))
        reply = exchange(client, auction.BUY, body)
        return rows(reply, auction.BUY_RESULT if kind == world else auction.LOT_UPDATE)

    def verify_receipts():
        """Compare the durable records after the two sales and check replay."""
        for key, role, prices, kind in (
            (fixture.TEST_KEY, seller, [35, 40], auction.SOLD_RECORD),
            (fixture.OTHER_KEY, member, [35], auction.BOUGHT_RECORD),
            (accounts["third"], outsider, [40], auction.BOUGHT_RECORD),
        ):
            with enter(case, web, game, key, role, scene) as (client, _):
                for _ in range(2):
                    packets = exchange(client, auction.ASK_HISTORY)
                    (body,) = [data for cmd, data in packets if cmd == auction.HISTORY_RESULT]
                    history = auction.AuctionRecordResponse.FromString(body)
                    assert sorted(history.prices) == prices
                    assert list(history.item_ids) == [item] * len(prices)
                    assert list(history.types) == [kind] * len(prices)
        assert holdings() == [(175, 0), (65, 1), (60, 1)]
        assert [balances(web, game, role) for role in participants] == ordinary

    with serve() as (web, game):
        assert game.auction.buyout_starting_balance is not None
        (item,) = game.auction.items
        scene = game.market.scene_class
        participants = []
        tokens = []
        for account, name in (("local", "Seller"), ("second", "Member"), ("third", "Visitor")):
            token, _ = case.ticket(web, accounts[account])
            tokens.append(token)
            role = game.create_role(account, name, {2: 0, 3: 9, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            game.save_position(
                account,
                role,
                game.scenes[scene].spawn,
                scene=game.scenes[scene],
                ground_profile=game.scenes[scene].ground_profile,
            )
            participants.append(role)
            post(token, "/world/enter", character_id=role, locale="EN")
        seller, member, outsider = participants
        guild_id = post(tokens[0], "/world/guild", action="create", name="Bid Hall")["guild"]["id"]
        post(tokens[0], "/world/guild", action="invite", target=member)
        post(tokens[1], "/world/guild", action="accept", guild_id=guild_id)
        ordinary = [balances(web, game, role) for role in participants]
        now = joined + 86_300
        assert game.grant_item("local", seller, item, 2)
        assert holdings() == [(100, 2), (100, 0), (100, 0)]
        expires = now + 600
        lots = []
        for guild_only in (False, True):
            created = post(
                tokens[0],
                f"/characters/{seller}/auction/test-bids",
                action="create",
                guild_only=guild_only,
                item_guid=bag_stack(web, seller, item).guid,
                expires_at=expires,
            )
            lots.append(created["lot_id"])
        public_guid, private_guid = ledger.WORLD_BID_GUID_BASE + lots[0], MAX_BAG_GUID + lots[1]
        assert holdings() == [(100, 0)] * 3

        with enter(case, web, game, fixture.OTHER_KEY, member, scene) as (client, _):
            look = integer(1, 0) + integer(2, auction.BIDDING_VIEW) + integer(4, 100)
            (page,) = rows(exchange(client, auction.LOOK, look), auction.LOOK_RESULT)
            public_row = dict(scalar_fields(page[18]))
            assert (page[19], public_row[1], public_row[2]) == (1, public_guid, auction.BIDDING_STATE)
            assert dict(scalar_fields(public_row[4]))[1] == item
            assert bid(client, world, public_guid, 25) == [{1: public_guid}]
            assert not bid(client, world, public_guid, 25)
            now = joined + 86_399
            assert not bid(client, guild, private_guid, 35)
            assert holdings() == [(100, 0), (75, 0), (100, 0)]
            now += 1
            reply = exchange(client, auction.GUILD_INFO_REQUEST, integer(1, guild))
            (listing,) = rows(reply, auction.GUILD_INFO_RESULT)
            private_row = dict(scalar_fields(listing[2]))
            assert (private_row[1], private_row[2]) == (private_guid, auction.BIDDING_STATE)
            assert dict(scalar_fields(private_row[4]))[1] == item
            (update,) = bid(client, guild, private_guid, 35)
            leading = dict(scalar_fields(update[2]))
            assert (update[1], leading[9], leading[11]) == (guild, 35, member)
            assert holdings() == [(100, 0), (40, 0), (100, 0)]

        with enter(case, web, game, accounts["third"], outsider, scene) as (client, _):
            assert not bid(client, guild, private_guid, 50)
            assert bid(client, world, public_guid, 40) == [{1: public_guid}]
            assert holdings() == [(100, 0), (65, 0), (60, 0)]

    now = expires - 1
    with serve() as (web, game):
        assert holdings() == [(100, 0), (65, 0), (60, 0)]
        with enter(case, web, game, fixture.OTHER_KEY, member, scene) as (client, _):
            now = expires
            for kind, guid, winner, price in ((guild, private_guid, member, 35), (world, public_guid, outsider, 40)):
                refresh = integer(1, kind) + integer(2, guid)
                for _ in range(2):
                    (update,) = rows(exchange(client, auction.LOT_REFRESH, refresh), auction.LOT_UPDATE)
                    row = dict(scalar_fields(update[2]))
                    assert (update[1], row[1], row[2], row[5], row[9], row[11]) == (
                        kind,
                        guid,
                        auction.FINISHED_STATE,
                        0,
                        price,
                        winner,
                    )
        verify_receipts()
    with serve() as (web, game):
        verify_receipts()
