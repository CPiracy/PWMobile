"""Keep committed auction delivery snapshots ordered on a live buyer connection."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from functools import partial
from threading import Event
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.fixture_fields import integer, scalar_fields

from pwm.game import global_auction, local_auction_bid
from pwm.game.global_game import GameHandler, GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import YUANBAO, wallet_balance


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

    def test_expired_return_during_second_entry_reaches_the_seller_bag(self):
        """Reconcile returns before and after the snapshot, including queued scene updates."""
        for scene_players in (False, True):
            for before_read in (False, True):
                with self.subTest(scene_players=scene_players, before_read=before_read):
                    self.database = self.directory / f"return-{scene_players}-{before_read}.sqlite3"
                    self.check_expired_return_during_second_entry(scene_players=scene_players, before_read=before_read)

    def check_expired_return_during_second_entry(self, *, scene_players, before_read):
        """Settle a personal return at either side of the seller's inventory read.

        Args:
            scene_players: Enable queued scene updates.
            before_read: Settle before reading the initial bag snapshot.
        """
        item = 820702
        bag = {"slots": 1, "items": {str(item): {"bound": False, "max_stack": 5}}}
        factory = partial(GlobalGameServer, test_bid_credits=100, scene_players=scene_players)
        with self.serve(bag=bag, game_factory=factory) as (web, game):
            web.clock = lambda: 100

            def action(token, role, operation, **fields):
                """Request a synthetic auction operation for an owned role.

                Args:
                    token: Local fixture account token.
                    role: Character performing the action.
                    operation: Test auction action.
                    **fields: Action parameters.

                Returns:
                    HTTP status and parsed result.
                """
                return fixture.request(
                    web.server_port,
                    "POST",
                    f"/characters/{role}/auction/test-bids",
                    token,
                    {"action": operation, **fields},
                )

            token, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as seller:
                self.take(seller, 10003)
                role = self.create(seller, "ReturningSeller")
                self.read_scene(seller, role)
                seller.send(10276, integer(1, 1))
                self.replies(seller)
                self.assertTrue(game.grant_item("local", role, item, 2))
                stack = dict(scalar_fields(self.take(seller, 10408)[3]))
                status, created = action(token, role, "create", expires_at=200, item_guid=stack[2])
                self.assertEqual(status, 200)
                self.assertEqual(dict(scalar_fields(self.take(seller, 10408)[3]))[4], 1)

            observer_token, _ = self.ticket(web, fixture.OTHER_KEY)
            observer = game.create_role("second", "ExpiryObserver", {2: 0, 3: 1}, [])["id"]
            sibling = game.create_role("local", "SellerSibling", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            web.clock = lambda: 200
            paused, release = Event(), Event()
            sync, publish = GameHandler.sync_bag, GameHandler.publish_bag_slots

            def pause():
                """Wait until the independent observer has committed the return."""
                if not paused.is_set():
                    paused.set()
                    if not release.wait(5):
                        raise TimeoutError("Test did not release the entry snapshot")

            def pause_before_read(handler):
                """Delay the original inventory read.

                Args:
                    handler: Seller connection under test.

                Returns:
                    The published inventory snapshot.
                """
                if handler.role_id == role:
                    pause()
                return sync(handler)

            def pause_after_read(handler, slots, **kwargs):
                """Delay the entry snapshot after its original inventory read.

                Args:
                    handler: Selected game connection.
                    slots: Published inventory changes.
                    **kwargs: Publication options forwarded to the original handler.
                """
                if handler.role_id == role and kwargs.get("recipient_id") is None:
                    pause()
                return publish(handler, slots, **kwargs)

            def bag_quantities(client):
                """Collect bag quantities until the acknowledged heartbeat.

                Args:
                    client: Seller connection.

                Returns:
                    Reported stack counts in delivery order.
                """
                return [
                    dict(scalar_fields(dict(scalar_fields(body))[3]))[4]
                    for command, body in self.replies(client)
                    if command == 10408
                ]

            def select(client, selected):
                """Wait for the selected role's fresh scene before acknowledging entry.

                Args:
                    client: Seller connection.
                    selected: Character ID to enter.
                """
                client.send(11271, integer(1, selected))
                self.take(client, 12354)
                self.read_scene(client, selected)

            with self.connect(game, ticket) as seller:
                self.take(seller, 10003)
                select(seller, role)
                barrier = (
                    patch.object(GameHandler, "sync_bag", pause_before_read)
                    if before_read
                    else patch.object(GameHandler, "publish_bag_slots", pause_after_read)
                )
                with barrier:
                    seller.send(10276, integer(1, 1))
                    try:
                        self.assertTrue(paused.wait(3))
                        status, outcome = action(observer_token, observer, "read", lot_id=created["lot_id"])
                        self.assertEqual((status, outcome["closure"]), (200, "expired"))
                        with web.transaction() as database:
                            self.assertEqual(load_bag(database, role)[0].quantity, 2)
                    finally:
                        release.set()
                    quantities = bag_quantities(seller)
                self.assertEqual(quantities, [2] if before_read else [1, 2])
                seller.send(10276, integer(1, 1))
                self.assertEqual(bag_quantities(seller), [])
                self.assertEqual(action(observer_token, observer, "read", lot_id=created["lot_id"])[0], 200)
                self.assertEqual(bag_quantities(seller), [])
                for selected, expected in ((sibling, [0]), (role, [2])):
                    seller.send(11386, integer(1, 2))
                    self.assertIn(12737, dict(self.replies(seller)))
                    select(seller, selected)
                    seller.send(10276, integer(1, 1))
                    self.assertEqual(bag_quantities(seller), expected)
                    self.assertEqual(bag_quantities(seller), [])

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

    def test_distinct_buyouts_do_not_rewind_the_sellers_balance(self):
        """Publish the current proceeds when the first buyer finishes notifying last."""
        bag = {"slots": 2, "items": {"2245": {"max_stack": 10, "bound": False}}}
        auction = {
            "items": [2245],
            "starting_silver": 100,
            "max_lots": 2,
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
        third_key = "auction-third-account-key-used-by-this-test"
        keys = (fixture.TEST_KEY, fixture.OTHER_KEY, third_key)
        accounts = fixture.ACCOUNTS | {"third": third_key}
        scene_config = {485: 1, 587: 0, 2147: 1}

        with self.serve(bag=bag, auction=auction, accounts=accounts) as (web, game), ExitStack() as connections:
            members = []
            for key, name in zip(keys, ("SellingRole", "BuyerNorth", "BuyerWest")):
                token, ticket = self.ticket(web, key)
                client = connections.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                role = self.create(client, name)
                self.read_scene(client, role, config=scene_config)
                if key == fixture.TEST_KEY:
                    seller = client
                    seller.send(10276, integer(1, 1))
                    self.take(seller, 11606)
                    self.assertEqual(self.take(seller, 12432), {1: role, 10: 100, 12: 75, 51: 0})
                members.append((token, role))

            lots = []
            seller_id = members[0][1]
            for _ in range(2):
                self.assertTrue(game.grant_item("local", seller_id, 2245, 1))
                guid = dict(scalar_fields(self.take(seller, 10408)[3]))[2]
                seller.send(12061, integer(1, guid) + integer(2, 10) + integer(3, 30))
                listing = dict(self.replies(seller))[12276]
                lots.append(dict(scalar_fields(dict(scalar_fields(listing))[1]))[1])

            def buy(index):
                """Buy a separate fixed-price lot through the owner's HTTP route."""
                token, role = members[index]
                return fixture.request(
                    web.server_port,
                    "POST",
                    f"/characters/{role}/auction/buyout",
                    token,
                    {"lot_id": lots[index - 1], "price": 30},
                )

            first_sale, release = Event(), Event()
            lookup = game.active_handler

            def delay_first_seller_lookup(account, role_id=None):
                """Let the second sale publish before the first one reaches the seller."""
                if role_id == seller_id and not first_sale.is_set():
                    first_sale.set()
                    self.assertTrue(release.wait(5))
                return lookup(account, role_id)

            with (
                patch.object(game, "active_handler", side_effect=delay_first_seller_lookup),
                ThreadPoolExecutor(1) as pool,
            ):
                first = pool.submit(buy, 1)
                try:
                    self.assertTrue(first_sale.wait(3))
                    self.assertEqual(buy(2)[0], 200)
                finally:
                    release.set()
                self.assertEqual(first.result(timeout=5)[0], 200)
            self.assertEqual(buy(1)[0], 200)
            with web.transaction() as db:
                self.assertEqual(wallet_balance(db, seller_id, YUANBAO, 0), 135)
            updates = [dict(scalar_fields(body))[12] for opcode, body in self.replies(seller) if opcode == 12432]
            self.assertEqual(updates[-1], 135)

    def test_seller_entry_snapshot_cannot_rewind_buyout_balance(self):
        """Settle a virtual sale between reading the entry wallet and sending its snapshot."""
        item = 700001
        bag = {"slots": 2, "items": {str(item): {"max_stack": 10, "bound": False}}}
        auction = {
            "items": [item],
            "starting_silver": 100,
            "max_lots": 2,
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
        factory = partial(GlobalGameServer, scene_players=True)
        with self.serve(bag=bag, auction=auction, game_factory=factory) as (web, game):
            web.clock = lambda: 100
            appearance = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}
            seller = game.create_role("local", "EntrySeller", appearance, [42, 131])["id"]
            buyer = game.create_role("second", "EntryBuyer", appearance, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", seller, item, 1))
            with web.transaction(write=True) as db:
                (stack,) = load_bag(db, seller).values()
                self.assertIsNotNone(global_auction.list_stack(db, game.auction, seller, stack.guid, 10, 30, 100))
                lot = global_auction.LOT_GUID_BASE + global_auction.owned_lots(db, seller)[0]["id"]
            buyer_token, _ = self.ticket(web, fixture.OTHER_KEY)
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            read, release, sold = Event(), Event(), Event()
            snapshot = []
            publish = GameHandler.publish_wallet
            publish_balance = GameHandler.publish_auction_balance

            def pause_wallet(handler, balances, **kwargs):
                """Hold the initial balance until the committed sale reaches its notification.

                Args:
                    handler: Seller's active game connection.
                    balances: Amounts read for the initial wallet snapshot.
                    **kwargs: Options for the original wallet publisher.
                """
                if handler.role_id == seller and YUANBAO in balances and not read.is_set():
                    snapshot.append((balances[YUANBAO], handler.send_lock.locked()))
                    read.set()
                    if not release.wait(5):
                        raise TimeoutError("Test did not release the wallet snapshot")
                return publish(handler, balances, **kwargs)

            def committed_payout(handler, role_id):
                """Signal the seller's committed proceeds before taking the send lock.

                Args:
                    handler: Connection receiving a committed auction balance.
                    role_id: Exact role credited or charged by the sale.
                """
                if role_id == seller:
                    sold.set()
                return publish_balance(handler, role_id)

            def buy():
                """Complete the fictional auction sale through its ordinary local API.

                Returns:
                    HTTP status and parsed purchase receipt.
                """
                return fixture.request(
                    web.server_port,
                    "POST",
                    f"/characters/{buyer}/auction/buyout",
                    buyer_token,
                    {"lot_id": lot, "price": 30},
                )

            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, seller))
                self.take(client, 12354)
                self.read_scene(client, seller, config={485: 1, 587: 0, 2147: 1})
                with (
                    patch.object(GameHandler, "publish_wallet", pause_wallet),
                    patch.object(GameHandler, "publish_auction_balance", committed_payout),
                    ThreadPoolExecutor(max_workers=1) as pool,
                ):
                    client.send(10276, integer(1, 1))
                    try:
                        self.assertTrue(read.wait(3))
                        self.assertEqual(snapshot, [(75, True)])
                        completed = pool.submit(buy)
                        self.assertTrue(sold.wait(3))
                        with web.transaction() as db:
                            self.assertEqual(wallet_balance(db, seller, YUANBAO, 0), 105)
                            self.assertEqual(wallet_balance(db, buyer, YUANBAO, 0), 45)
                    finally:
                        release.set()
                    self.assertEqual(completed.result(timeout=5)[0], 200)
                    updates = [
                        fields[12]
                        for command, body in self.replies(client)
                        if command == 12432 and 12 in (fields := dict(scalar_fields(body)))
                    ]
                self.assertEqual(updates, [75, 105])
                self.assertEqual(buy()[0], 200)
                self.assertNotIn(12432, dict(self.replies(client)))
