"""Reject new fixed-price purchases when their saved stack cannot be delivered."""

import pytest
import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.fixture_fields import integer
from test_local_world import request

from pwm.game import global_auction as auction
from pwm.game.global_inventory import consume_item_stack, load_bag
from pwm.game.global_mail import claim, inbox
from pwm.game.global_shop import YUANBAO, wallet_balance

ITEM = 2245
OTHER_ITEM = 2301
APPEARANCE = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}
BAG = {
    "slots": 2,
    "items": {str(ITEM): {"max_stack": 5, "bound": False}, str(OTHER_ITEM): {"max_stack": 10, "bound": False}},
}
AUCTION = {
    "items": [ITEM],
    "starting_silver": 100,
    "max_lots": 1,
    "base_min": 10,
    "base_max": 50,
    "buyout_min": 20,
    "buyout_max": 100,
    "fee_rate": 3,
    "max_fee": 22,
    "step_percent": 5,
    "presentation_seconds": 90,
    "buyout_starting_balance": 75,
}


@pytest.mark.parametrize("missing", [False, True])
def test_auction_rejects_unclaimable_mail_after_catalog_reload(tmp_path, missing):
    """Retain the original quote and escrow until a mailbox delivery can be claimed.

    Args:
        tmp_path: Disposable database directory.
        missing: Remove the item instead of reducing its maximum stack size.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "auction.sqlite3"
    with case.serve(bag=BAG, auction=AUCTION) as (web, game):
        web.clock = lambda: 100
        seller = game.create_role("local", "RetainedSeller", APPEARANCE, [42, 131])["id"]
        buyer = game.create_role("second", "RetainedBuyer", APPEARANCE, [42, 131])["id"]
        assert game.grant_item("local", seller, ITEM, 3)
        with web.transaction(write=True) as db:
            (stack,) = load_bag(db, seller).values()
            assert auction.list_stack(db, game.auction, seller, stack.guid, 10, 30, 100)
            (listed,) = auction.owned_lots(db, seller)
            guid = auction.LOT_GUID_BASE + listed["id"]

    def buy(web, token):
        """Submit the same order against the current profile.

        Args:
            web: Active web server on the saved database.
            token: Buyer authorization.

        Returns:
            Status and decoded purchase receipt or rejection.
        """
        return request(
            web.server_port, "POST", f"/characters/{buyer}/auction/buyout", token, {"lot_id": guid, "price": 30}
        )

    changed = {"slots": 2, "items": {str(OTHER_ITEM): BAG["items"][str(OTHER_ITEM)]}}
    auction_profile = AUCTION | {"items": [OTHER_ITEM]}
    if not missing:
        changed["items"][str(ITEM)] = {"max_stack": 1, "bound": False}
        auction_profile = AUCTION
    with case.serve(bag=changed, auction=auction_profile) as (web, game):
        web.clock = lambda: 110
        token, _ = case.ticket(web, fixture.OTHER_KEY)
        for _ in range(2):
            assert buy(web, token) == (409, {"error": "auction_item_unavailable"})
        with web.transaction() as db:
            assert wallet_balance(db, buyer, YUANBAO, 75) == 75
            assert wallet_balance(db, seller, YUANBAO, 75) == 75
            assert not auction.sale_history(db, buyer)
            assert not inbox(db, buyer, 110)
            assert not load_bag(db, seller) and not load_bag(db, buyer)
            assert auction.owned_lots(db, seller) == [listed]

    restored = BAG if missing else {"slots": 2, "items": BAG["items"] | {str(ITEM): {"max_stack": 2, "bound": False}}}
    expected_quantities = [3] if missing else [1, 2]
    with case.serve(bag=restored, auction=AUCTION) as (web, game):
        web.clock = lambda: 120
        token, _ = case.ticket(web, fixture.OTHER_KEY)
        status, receipt = buy(web, token)
        assert status == 200 and receipt["price"] == 30
        assert buy(web, token) == (200, receipt)
        with web.transaction() as db:
            (sale,) = auction.sale_history(db, buyer)
            assert (sale["price"], sale["quantity"], sale["purchased_at"]) == (30, 3, 120)
            (mail,) = inbox(db, buyer, 120)
            assert (mail.guid, mail.item_id, mail.quantity) == (receipt["mail_guid"], ITEM, 3)
            assert wallet_balance(db, seller, YUANBAO, 75) == 105
            assert wallet_balance(db, buyer, YUANBAO, 75) == 45
    with case.serve(bag=changed, auction=auction_profile) as (web, game):
        web.clock = lambda: 130
        token, _ = case.ticket(web, fixture.OTHER_KEY)
        assert buy(web, token) == (200, receipt)
        with web.transaction(write=True) as db:
            assert claim(db, buyer, mail.guid, 130, game.bag, game.wallet_defaults) is None
            assert inbox(db, buyer, 130) == [mail]
            assert not load_bag(db, buyer)
            assert auction.sale_history(db, buyer) == [sale]
            assert wallet_balance(db, buyer, YUANBAO, 75) == 45
            assert wallet_balance(db, seller, YUANBAO, 75) == 105

    with case.serve(bag=restored, auction=AUCTION) as (web, game):
        web.clock = lambda: 140
        token, ticket = case.ticket(web, fixture.OTHER_KEY)
        assert buy(web, token) == (200, receipt)
        with case.connect(game, ticket) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, buyer))
            case.take(client, 12354)
            case.read_scene(client, buyer, config={485: 1, 587: 0, 2147: 1})
            client.send(10276, integer(1, 1))
            practice_fixture.GlobalPracticeTest.replies(case, client)
            payload = integer(1, 1) + integer(2, mail.guid)
            client.send(10210, payload)
            packets = practice_fixture.GlobalPracticeTest.replies(case, client)
            assert [number for number, _ in packets].count(10408) == len(expected_quantities)
            client.send(10210, payload)
            assert practice_fixture.GlobalPracticeTest.replies(case, client) == []
        with web.transaction() as db:
            assert sorted(stack.quantity for stack in load_bag(db, buyer).values()) == expected_quantities
            assert inbox(db, buyer, 140)[0].claimed
            assert wallet_balance(db, buyer, YUANBAO, 75) == 45
            assert wallet_balance(db, seller, YUANBAO, 75) == 105
            assert auction.sale_history(db, buyer) == [sale]


def test_auction_overflow_preserves_a_stack_after_its_limit_shrinks(tmp_path):
    """Use the authored mail fallback when a queued order no longer fits as one stack.

    Args:
        tmp_path: Disposable database directory.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "auction.sqlite3"
    policy = "bag"

    def configured(world, *args, **kwargs):
        """Start the world with the selected delivery policy.

        Args:
            world: Local account and database owner.
            *args: Game listener arguments.
            **kwargs: Game profile options.

        Returns:
            Configured game listener.
        """
        world.settings.economy.delivery["auction"] = policy
        return fixture.GlobalGameServer(world, *args, **kwargs)

    with case.serve(bag=BAG, auction=AUCTION, game_factory=configured) as (web, game):
        web.clock = lambda: 100
        seller = game.create_role("local", "OverflowSeller", APPEARANCE, [42, 131])["id"]
        buyer = game.create_role("second", "OverflowBuyer", APPEARANCE, [42, 131])["id"]
        assert game.grant_item("local", seller, ITEM, 3)
        assert game.grant_item("second", buyer, OTHER_ITEM, 11)
        with web.transaction(write=True) as db:
            (stack,) = load_bag(db, seller).values()
            assert auction.list_stack(db, game.auction, seller, stack.guid, 10, 30, 100)
            (listed,) = auction.owned_lots(db, seller)
            quote = {"lot_id": auction.LOT_GUID_BASE + listed["id"], "price": 30}
    changed = {"slots": 2, "items": BAG["items"] | {str(ITEM): {"max_stack": 2, "bound": False}}}
    with case.serve(bag=changed, auction=AUCTION, game_factory=configured) as (web, game):
        web.clock = lambda: 110
        token, _ = case.ticket(web, fixture.OTHER_KEY)
        path = f"/characters/{buyer}/auction/buyout"
        assert request(web.server_port, "POST", path, token, quote) == (409, {"error": "auction_item_unavailable"})
        with web.transaction() as db:
            assert len(load_bag(db, buyer)) == 2
            assert wallet_balance(db, buyer, YUANBAO, 75) == 75
            assert auction.owned_lots(db, seller) == [listed]
            assert not inbox(db, buyer, 110)
    policy = "bag_or_mail"
    with case.serve(bag=changed, auction=AUCTION, game_factory=configured) as (web, game):
        web.clock = lambda: 120
        token, _ = case.ticket(web, fixture.OTHER_KEY)
        status, receipt = request(web.server_port, "POST", path, token, quote)
        assert status == 200 and receipt["price"] == 30
        assert request(web.server_port, "POST", path, token, quote) == (200, receipt)
        with web.transaction(write=True) as db:
            (letter,) = inbox(db, buyer, 120)
            assert (letter.guid, letter.quantity) == (receipt["mail_guid"], 3)
            assert claim(db, buyer, letter.guid, 120, game.bag, game.wallet_defaults) is None
            assert wallet_balance(db, buyer, YUANBAO, 75) == 45
            assert wallet_balance(db, seller, YUANBAO, 75) == 105
            assert not auction.owned_lots(db, seller)
            (sale,) = auction.sale_history(db, buyer)
            assert (sale["price"], sale["quantity"]) == (30, 3)
            for slot, filler in load_bag(db, buyer).items():
                consume_item_stack(db, buyer, slot, filler, filler.quantity)
            assert claim(db, buyer, letter.guid, 120, game.bag, game.wallet_defaults) is not None
            assert claim(db, buyer, letter.guid, 120, game.bag, game.wallet_defaults) is None
            assert sorted(stack.quantity for stack in load_bag(db, buyer).values()) == [1, 2]
