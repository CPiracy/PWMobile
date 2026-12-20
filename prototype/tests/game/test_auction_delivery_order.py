"""Keep committed auction delivery snapshots ordered on a live buyer connection."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Event
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.fixture_fields import integer, scalar_fields

from pwm.game import local_auction_bid
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import wallet_balance


class AuctionDeliveryOrderTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_two_expired_bids_never_rewind_the_buyers_bag_snapshot(self):
        """Settle distinct lots while the first post-commit delivery is delayed."""
        item = 820702
        third_key = "synthetic-second-auction-seller-order-test-key"
        accounts = fixture.ACCOUNTS | {"third": third_key}
        bag = {"slots": 1, "items": {str(item): {"bound": False, "max_stack": 5}}}
        factory = partial(GlobalGameServer, test_bid_credits=100, scene_players=True)
        currency = local_auction_bid.BID_CREDIT_CURRENCY
        with self.serve(bag=bag, accounts=accounts, game_factory=factory) as (web, game):
            now = 10000
            deadline = 10050
            web.clock = lambda: now

            def action(token, role, operation, **fields):
                """Perform one local synthetic bid action for an owned role."""
                return fixture.request(
                    web.server_port,
                    "POST",
                    f"/characters/{role}/auction/test-bids",
                    token,
                    {"action": operation, **fields},
                )

            buyer_token, buyer_ticket = self.ticket(web, fixture.OTHER_KEY)
            with self.connect(game, buyer_ticket) as buyer:
                self.take(buyer, 10003)
                buyer_id = self.create(buyer, "OrderedBuyer")
                self.read_scene(buyer, buyer_id)
                buyer.send(10276, integer(1, 1))
                self.replies(buyer)
                lots = []
                for account, key, name, amount in (
                    ("local", fixture.TEST_KEY, "SellerFirst", 20),
                    ("third", third_key, "SellerSecond", 30),
                ):
                    token, _ = self.ticket(web, key)
                    role = game.create_role(account, name, {2: 0, 3: 1}, [])["id"]
                    self.assertTrue(game.grant_item(account, role, item, 1))
                    with web.transaction() as database:
                        (stack,) = load_bag(database, role).values()
                    status, created = action(token, role, "create", expires_at=deadline, item_guid=stack.guid)
                    self.assertEqual(status, 200, created)
                    lot_id = created["lot_id"]
                    self.assertEqual(action(buyer_token, buyer_id, "bid", lot_id=lot_id, amount=amount)[0], 200)
                    lots.append((token, role, lot_id, amount))

                now = deadline
                entered, release, second_published = Event(), Event(), Event()
                publish = game.publish_bid_delivery

                def delayed_publish(account_id, role_id, delivered):
                    """Pause the first callback after its sale has committed."""
                    self.assertEqual((account_id, role_id), ("second", buyer_id))
                    if not entered.is_set():
                        entered.set()
                        self.assertTrue(release.wait(5))
                        publish(account_id, role_id, delivered)
                    else:
                        publish(account_id, role_id, delivered)
                        second_published.set()

                def settle(lot):
                    """Read an expired lot from its independent seller session."""
                    token, role, lot_id, _ = lot
                    return action(token, role, "read", lot_id=lot_id)

                with (
                    patch.object(game, "publish_bid_delivery", side_effect=delayed_publish),
                    ThreadPoolExecutor(max_workers=2) as workers,
                ):
                    first = workers.submit(settle, lots[0])
                    try:
                        self.assertTrue(entered.wait(3))
                        with web.transaction() as database:
                            (first_stack,) = load_bag(database, buyer_id).values()
                            self.assertEqual(first_stack.quantity, 1)
                        second = workers.submit(settle, lots[1])
                        self.assertTrue(second_published.wait(3))
                    finally:
                        release.set()
                    outcomes = [first.result(timeout=5), second.result(timeout=5)]

                for (status, result), (_, _, lot_id, amount) in zip(outcomes, lots, strict=True):
                    self.assertEqual(status, 200, result)
                    self.assertEqual(
                        (result["lot_id"], result["closed_at"], result["closure"]),
                        (lot_id, deadline, "sold"),
                    )
                    self.assertEqual(
                        result["delivery"],
                        {"item_id": item, "recipient_id": buyer_id, "price": amount},
                    )

                with web.transaction() as database:
                    (saved_stack,) = load_bag(database, buyer_id).values()
                    self.assertEqual((saved_stack.item_id, saved_stack.quantity), (item, 2))
                    self.assertEqual(saved_stack.guid, first_stack.guid)
                    self.assertEqual(wallet_balance(database, buyer_id, currency, 100), 50)
                    for _, role, _, amount in lots:
                        self.assertEqual(wallet_balance(database, role, currency, 100), 100 + amount)
                    history = local_auction_bid.sale_history(database, buyer_id)
                    self.assertEqual(
                        {receipt["lot_id"] for receipt in history},
                        {lot[2] for lot in lots},
                    )
                    self.assertEqual(len(history), 2)

                updates = [
                    dict(scalar_fields(dict(scalar_fields(body))[3]))
                    for opcode, body in self.replies(buyer)
                    if opcode == 10408
                ]
                self.assertTrue(updates)
                for update in updates:
                    self.assertEqual((update[1], update[2]), (item, saved_stack.guid))
                quantities = [update[4] for update in updates]
                self.assertEqual(quantities, sorted(quantities))
                self.assertEqual(quantities[-1], saved_stack.quantity)
