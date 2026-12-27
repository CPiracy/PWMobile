"""Exercise the local auction after a committed settlement loses its HTTP response."""

import http.client
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from functools import partial
from threading import Event
from unittest.mock import patch

import test_global_game as fixture
from acceptance_trade import exchange, rows
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import request

from pwm.api.local_world import WorldHandler
from pwm.game import global_auction, local_auction_bid, local_guild
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import MAX_BAG_GUID

ITEM = 820702
THIRD_KEY = "third-synthetic-event-auction-test-key"
KEYS = (fixture.TEST_KEY, fixture.OTHER_KEY, THIRD_KEY)


class AuctionSettlementReconnectTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take = fixture.GlobalGameTest.take
    take_body = fixture.GlobalGameTest.take_body
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene

    @contextmanager
    def world(self, now):
        """Start the same local auction profile at the selected time."""
        bag = {"slots": 2, "items": {str(ITEM): {"bound": False, "max_stack": 5}}}
        with self.serve(
            accounts=fixture.ACCOUNTS | {"third": THIRD_KEY},
            bag=bag,
            game_factory=partial(GlobalGameServer, test_bid_credits=100),
        ) as (web, game):
            web.clock = lambda: now
            yield web, game

    def create_participants(self, web, game, names):
        """Create the roles and retain their authenticated API identities."""
        participants = []
        for key, name in zip(KEYS[: len(names)], names, strict=True):
            token, ticket = self.ticket(web, key)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, name)
                self.read_scene(client, role)
            participants.append((token, role))
        return tuple(participants)

    def relogin(self, web, participants):
        """Refresh independent HTTP sessions while preserving role identities."""
        return tuple(
            (self.ticket(web, key)[0], entry[1])
            for key, entry in zip(KEYS[: len(participants)], participants, strict=True)
        )

    def action(self, web, participant, name, **fields):
        """Use the authored auction endpoint for the given role."""
        token, role = participant
        return request(
            web.server_port, "POST", f"/characters/{role}/auction/test-bids", token, {"action": name, **fields}
        )

    def inventory(self, web, participant):
        """Return the persisted inventory visible to its owner."""
        status, received = request(web.server_port, "GET", f"/characters/{participant[1]}/inventory", participant[0])
        self.assertEqual(status, 200)
        return received["items"]

    @contextmanager
    def interrupted_settlement(self, web, game, seller, action, lot, expected_reply):
        """Pause after commit so another session can read, then lose the triggering response."""
        committed, release = Event(), Event()
        publish, reply = game.publish_bid_delivery, WorldHandler.reply
        lost = []

        def hold_delivery(*args):
            """Wait for the other session after the transaction commits."""
            committed.set()
            if not release.wait(5):
                raise TimeoutError("Test did not release the committed auction")
            publish(*args)

        def drop_reply(handler, status, value):
            """Close only the triggering socket instead of sending its result."""
            if handler.path == f"/characters/{seller[1]}/auction/test-bids" and all(
                value.get(key) == expected for key, expected in expected_reply.items()
            ):
                lost.append(value)
                handler.close_connection = True
                handler.connection.shutdown(socket.SHUT_RDWR)
                return
            return reply(handler, status, value)

        with (
            patch.object(game, "publish_bid_delivery", side_effect=hold_delivery) as delivered,
            patch.object(WorldHandler, "reply", drop_reply),
            ThreadPoolExecutor(1) as pool,
        ):
            closing = pool.submit(self.action, web, seller, action, lot_id=lot)
            try:
                self.assertTrue(committed.wait(5))
                yield lost
            finally:
                release.set()
            with self.assertRaises((http.client.RemoteDisconnected, ConnectionResetError)):
                closing.result(timeout=5)
            delivered.assert_called_once()
            self.assertEqual(len(lost), 1)

    @staticmethod
    def form_guild(db, seller, member, clock):
        """Join two roles in a guild before their first auction request.

        Args:
            db: Test world's current write transaction.
            seller: Owner session and role.
            member: Invited buyer session and role.
            clock: Source of the membership start time.

        Returns:
            Guild ID used to create lots and event rewards.
        """
        local_guild.create(db, seller[1], "AuctionGuild", clock=clock)
        local_guild.apply(db, seller[1], "local", {"action": "invite", "target": member[1]})
        guild_id = local_guild.membership(db, seller[1])["id"]
        local_guild.accept(db, member[1], guild_id, clock=clock)
        return guild_id

    @staticmethod
    def record_event(db, game, guild_id, seller, member):
        """Create or retry the same prize for its original participants."""
        return local_auction_bid.create_event_reward(
            db,
            "league-event",
            guild_id,
            [seller[1], member[1]],
            ITEM,
            game.bag,
            90,
            200,
            exclusive=False,
            world_duration=600,
        )

    def test_guild_winner_can_collect_a_paid_item_after_leaving_without_listing_access(self):
        """Keep the original buyer's receipt independent of current guild visibility."""
        with self.world(90) as (web, game):
            seller, buyer = self.create_participants(web, game, ("FormerSeller", "FormerBuyer"))
            with web.transaction(write=True) as db:
                self.form_guild(db, seller, buyer, web.clock)
            self.assertTrue(game.grant_item("local", seller[1], ITEM, 1))
            (stack,) = self.inventory(web, seller)
            lot = local_auction_bid.create_bid_lot(
                web.account_store, seller[1], 200, web.clock, bag=game.bag, item_guid=stack["guid"], guild_only=True
            )
            web.clock = lambda: 160
            local_auction_bid.place_bid(web.account_store, lot, buyer[1], 30, web.clock, initial=100, bag=game.bag)
            with web.transaction(write=True) as db:
                local_guild.leave(db, local_guild.membership(db, buyer[1]), buyer[1])
            self.assertEqual(self.action(web, buyer, "read", lot_id=lot)[0], 404)
            self.assertEqual(self.action(web, buyer, "history"), (200, {"sales": []}))
            self.assertEqual(self.inventory(web, buyer), [])
        with self.world(201) as (web, game):
            seller, buyer = self.relogin(web, (seller, buyer))
            for _ in range(2):
                self.assertEqual(self.action(web, buyer, "read", lot_id=lot)[0], 404)
                self.assertEqual(len(self.action(web, buyer, "history")[1]["sales"]), 1)
                (received,) = self.inventory(web, buyer)
                self.assertEqual((received["item_id"], received["quantity"]), (ITEM, 1))
            self.assertEqual(self.action(web, seller, "balance")[1]["available"], 130)
            self.assertEqual(self.action(web, buyer, "balance")[1]["available"], 70)

    def test_listing_reservation_updates_the_live_seller_and_restores_once_after_restart(self):
        """Publish the same held quantity in the bag and ledger after a successful listing."""
        from test_global_practice import GlobalPracticeTest

        with self.world(90) as (web, game):
            (seller,) = self.create_participants(web, game, ("LiveBidSeller",))
            self.assertTrue(game.grant_item("local", seller[1], ITEM, 2))
            token, ticket = self.ticket(web, fixture.TEST_KEY)
            seller = token, seller[1]
            (stack,) = self.inventory(web, seller)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, seller[1]))
                self.take(client, 12354)
                self.read_scene(client, seller[1])
                client.send(10276, integer(1, 1))
                GlobalPracticeTest.replies(self, client)

                def updates():
                    """Collect bag changes through the heartbeat boundary."""
                    return [
                        dict(scalar_fields(dict(scalar_fields(body))[3]))
                        for command, body in GlobalPracticeTest.replies(self, client)
                        if command == 10408
                    ]

                self.assertEqual(self.action(web, seller, "create", expires_at=90, item_guid=stack["guid"])[0], 400)
                self.assertEqual(updates(), [])
                self.assertEqual(self.inventory(web, seller), [stack])
                lots = []
                for remaining in (1, 0):
                    status, created = self.action(web, seller, "create", expires_at=200, item_guid=stack["guid"])
                    self.assertEqual(status, 200)
                    lots.append(created["lot_id"])
                    changed = updates()
                    self.assertEqual(len(changed), 1)
                    item = changed[0]
                    self.assertEqual(item[4], remaining)
                    if remaining:
                        self.assertEqual((item[1], item[2]), (ITEM, stack["guid"]))
                    self.assertEqual(
                        self.inventory(web, seller), [stack | {"quantity": remaining}] if remaining else []
                    )
                self.assertEqual(self.action(web, seller, "balance")[1]["available"], 100)
        with self.world(200) as (web, game):
            (seller,) = self.relogin(web, (seller,))
            for _ in range(2):
                self.assertEqual(self.action(web, seller, "history"), (200, {"sales": []}))
                self.assertEqual(sum(item["quantity"] for item in self.inventory(web, seller)), 2)
                self.assertEqual(self.action(web, seller, "balance")[1]["available"], 100)
                for lot in lots:
                    self.assertEqual(self.action(web, seller, "read", lot_id=lot)[1]["closure"], "expired")

    def test_records_recover_an_unsold_item_only_for_its_seller_after_restart(self):
        """Return one expired personal listing without its old ID or a sale."""
        with self.world(90) as (web, game):
            seller, other = self.create_participants(web, game, ("ReturnSeller", "OtherViewer"))
            self.assertTrue(game.grant_item("local", seller[1], ITEM, 1))
            (stack,) = self.inventory(web, seller)
            status, created = self.action(web, seller, "create", expires_at=200, item_guid=stack["guid"])
            self.assertEqual(status, 200)
            self.assertEqual(self.action(web, seller, "history"), (200, {"sales": []}))
            self.assertEqual(self.inventory(web, seller), [])
        with self.world(200) as (web, game):
            seller, other = self.relogin(web, (seller, other))
            self.assertEqual(self.action(web, other, "history"), (200, {"sales": []}))
            self.assertEqual(self.inventory(web, seller), [])
            history = self.action(web, seller, "history")
            self.assertEqual(history[0], 200)
            (returned,) = self.inventory(web, seller)
            self.assertEqual(returned, stack | {"guid": returned["guid"]})
            self.assertEqual(self.action(web, seller, "history"), history)
            self.assertEqual(self.inventory(web, seller), [returned])
            self.assertEqual(self.action(web, seller, "balance")[1]["available"], 100)
            with web.transaction() as db:
                state = local_auction_bid.read_bid_lot(db, created["lot_id"])
                self.assertEqual(state["closure"], "expired")

    def test_records_retry_an_expired_win_after_freeing_space_and_restarting(self):
        """Recover a held purchase without an old listing ID or a second charge."""
        from pwm.game.global_inventory import consume_item_stack, load_bag

        with self.world(90) as (web, game):
            seller, buyer = self.create_participants(web, game, ("HeldSeller", "HeldBuyer"))
            self.assertTrue(game.grant_item("local", seller[1], ITEM, 1))
            self.assertTrue(game.grant_item("second", buyer[1], ITEM, 10))
            (stack,) = self.inventory(web, seller)
            status, created = self.action(web, seller, "create", expires_at=200, item_guid=stack["guid"])
            self.assertEqual(status, 200)
            lot = created["lot_id"]
            self.assertEqual(self.action(web, buyer, "bid", lot_id=lot, amount=30)[0], 200)
            web.clock = lambda: 200
            self.assertEqual(self.action(web, seller, "read", lot_id=lot)[0], 409)
            self.assertEqual(self.action(web, seller, "balance")[1]["available"], 100)
            self.assertEqual(self.action(web, buyer, "balance")[1]["available"], 70)

        with self.world(201) as (web, game):
            token, ticket = self.ticket(web, fixture.OTHER_KEY)
            buyer = token, buyer[1]
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, buyer[1]))
                self.take(client, 12354)
                self.read_scene(client, buyer[1])
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.take(client, 10408)
                self.take(client, 10408)
                client.send(11627)
                self.assertEqual(self.take(client, 12867), {})
                with web.transaction(write=True) as db:
                    held = load_bag(db, buyer[1])
                    consume_item_stack(db, buyer[1], 0, held[0], 1)
                (seller,) = self.relogin(web, (seller,))
                self.assertEqual(self.action(web, seller, "history"), (200, {"sales": []}))
                client.send(11627)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 5)
                history = self.take(client, 12867)
                self.assertTrue(history)
                client.send(11627)
                self.assertEqual(self.take(client, 12867), history)
            with web.transaction() as db:
                self.assertEqual(len(local_auction_bid.sale_history(db, buyer[1])), 1)
                self.assertEqual(sum(slot.quantity for slot in load_bag(db, buyer[1]).values()), 10)
            self.assertEqual(self.action(web, seller, "balance")[1]["available"], 130)
            self.assertEqual(self.action(web, buyer, "balance")[1]["available"], 70)

    def test_native_selection_allows_guild_bids_and_refresh_without_selecting_an_http_role(self):
        """Use the acknowledged TCP role without granting access to the HTTP ledger."""
        with self.world(90) as (web, game):
            seller, member = self.create_participants(web, game, ("LotSeller", "LotBuyer"))
            game.test_guild_auction = True
            with web.transaction(write=True) as db:
                self.form_guild(db, seller, member, web.clock)
            self.assertTrue(game.grant_item("local", seller[1], ITEM, 1))
            (stack,) = self.inventory(web, seller)
            lot = local_auction_bid.create_bid_lot(
                web.account_store, seller[1], 200, web.clock, bag=game.bag, item_guid=stack["guid"], guild_only=True
            )
            web.clock = lambda: 160
            token, ticket = self.ticket(web, fixture.OTHER_KEY)
            buyer = token, member[1]
            row = integer(1, global_auction.GUILD_WAR_ACTIVITY) + integer(2, MAX_BAG_GUID + lot)
            bid = row + integer(3, 30) + integer(4, 0) + integer(5, ITEM)
            unavailable = (404, {"error": "auction_lot_unavailable"})
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, member[1]))
                self.take(client, 12354)
                self.read_scene(client, member[1], config={587: 0, 484: 1})
                exchange(client, 10276, integer(1, 1))
                self.assertEqual(self.action(web, buyer, "bid", lot_id=lot, amount=20), unavailable)
                (update,) = rows(exchange(client, global_auction.BUY, bid), global_auction.LOT_UPDATE)
                self.assertEqual(dict(scalar_fields(update[2]))[11], member[1])
                self.assertEqual(self.action(web, buyer, "read", lot_id=lot), unavailable)
                web.clock = lambda: 200
                for _ in range(2):
                    (update,) = rows(exchange(client, global_auction.LOT_REFRESH, row), global_auction.LOT_UPDATE)
                    result = dict(scalar_fields(update[2]))
                    self.assertEqual((result[2], result[9], result[11]), (global_auction.FINISHED_STATE, 30, member[1]))
            self.assertEqual(self.action(web, buyer, "balance"), (200, {"available": 70}))
            (delivery,) = self.inventory(web, buyer)
            self.assertEqual((delivery["item_id"], delivery["quantity"]), (ITEM, 1))

    def test_guild_bid_waiting_for_write_cannot_follow_lot_to_world(self):
        """Reject the original guild request when the item changes markets before the write."""
        from pwm.db.wallet import wallet_balance

        with self.world(90) as (web, game):
            seller, member = self.create_participants(web, game, ("AuctionSeller", "AuctionMember"))
            with web.transaction(write=True) as db:
                guild_id = self.form_guild(db, seller, member, web.clock)
                lot = self.record_event(db, game, guild_id, seller, member)

            now = 199
            web.clock = lambda: now
            game.test_guild_auction = True
            place = local_auction_bid.place_bid

            def cross_reset(*args, **kwargs):
                """Move to the World opening after the guild listing has been read."""
                nonlocal now
                now = 14400
                return place(*args, **kwargs)

            _, ticket = self.ticket(web, fixture.OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, member[1]))
                self.take(client, 12354)
                self.read_scene(client, member[1], config={587: 0, 484: 1})
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                bid = integer(1, 0) + integer(2, MAX_BAG_GUID + lot) + integer(3, 70) + integer(4, 0) + integer(5, ITEM)
                with patch.object(local_auction_bid, "place_bid", side_effect=cross_reset) as write:
                    client.send(12500, bid)
                    client.send(1)
                    self.take(client, 2)
                    write.assert_called_once()
            with web.transaction(write=True) as db:
                local_auction_bid.advance_event_rewards(db, now)
                state = local_auction_bid.read_bid_lot(db, lot)
                self.assertNotIn("guild_id", state)
                self.assertIsNone(state["bidder_id"])
                self.assertEqual(wallet_balance(db, member[1], local_auction_bid.BID_CREDIT_CURRENCY, 100), 100)

    def test_public_event_sale_is_committed_before_lost_reply_and_reentry(self):
        """Restore migrated lot, saved shares and winning delivery without repeating settlement."""

        with self.world(90) as (web, game):
            participants = self.create_participants(web, game, ("AuctionSeller", "AuctionMember", "AuctionWinner"))
            seller, member, winner = participants
            with web.transaction(write=True) as db:
                guild_id = self.form_guild(db, seller, member, web.clock)
                lot = self.record_event(db, game, guild_id, seller, member)
            self.assertFalse(
                local_auction_bid.close_bid_lot(
                    web.account_store, lot, web.clock, initial=100, owner_id=seller[1], bag=game.bag, role_selected=True
                )
            )

        with self.world(14400) as (web, game):
            seller, member, winner = self.relogin(web, participants)
            self.assertEqual(
                self.action(web, winner, "bid", lot_id=lot, amount=100),
                (200, {"lot_id": lot, "amount": 100, "balance_after": 0}),
            )
            state = self.action(web, winner, "read", lot_id=lot)[1]
            self.assertEqual(state["expires_at"], 15000)
            self.assertNotIn("guild_id", state)
            self.assertEqual(self.action(web, seller, "close", lot_id=lot), (200, {"lot_id": lot, "closed": False}))

        with self.world(15000) as (web, game), ExitStack() as stack:
            seller, member, winner = self.relogin(web, participants)
            with self.interrupted_settlement(
                web, game, seller, "read", lot, {"lot_id": lot, "closed_at": 15000}
            ) as lost:
                token, ticket = self.ticket(web, THIRD_KEY)
                winner = (token, winner[1])
                client = stack.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                client.send(11271, integer(1, winner[1]))
                self.take(client, 12354)
                self.read_scene(client, winner[1])
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                item = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((item[1], item[4]), (ITEM, 1))
                status, settled = self.action(web, winner, "read", lot_id=lot)
                self.assertEqual((status, settled["closure"]), (200, "sold"))
                self.assertEqual(settled["delivery"], {"item_id": ITEM, "recipient_id": winner[1], "price": 100})
            self.assertEqual(lost, [settled])

        with self.world(15001) as (web, game):
            seller, member, winner = self.relogin(web, participants)
            self.assertEqual(self.action(web, seller, "close", lot_id=lot), (200, {"lot_id": lot, "closed": False}))
            self.assertEqual(self.action(web, winner, "read", lot_id=lot), (200, settled))
            for participant, balance, side in (
                (seller, 145, "participant"),
                (member, 145, "participant"),
                (winner, 0, "buyer"),
            ):
                self.assertEqual(self.action(web, participant, "balance"), (200, {"available": balance}))
                status, history = self.action(web, participant, "history")
                self.assertEqual(status, 200)
                (sale,) = history["sales"]
                self.assertEqual((sale["lot_id"], sale["side"], sale["price"]), (lot, side, 100))
                if side == "participant":
                    self.assertEqual(sale["payout"], 45)
            (item,) = self.inventory(web, winner)
            self.assertEqual((item["item_id"], item["quantity"]), (ITEM, 1))
            with web.transaction(write=True) as db:
                self.assertEqual(self.record_event(db, game, guild_id, seller, member), lot)

    def test_return_after_cancel_is_not_repeated_when_close_reply_is_lost(self):
        """Restore a cancelled personal lot and its single returned item after restart."""
        with self.world(90) as (web, game):
            seller, observer = self.create_participants(web, game, ("CancelOwner", "CancelObserver"))
            self.assertTrue(game.grant_item("local", seller[1], ITEM, 1))
            (stack,) = self.inventory(web, seller)
            status, created = self.action(web, seller, "create", expires_at=200, item_guid=stack["guid"])
            self.assertEqual(status, 200)
            lot = created["lot_id"]
            web.clock = lambda: 110
            with self.interrupted_settlement(web, game, seller, "close", lot, {"lot_id": lot, "closed": True}):
                status, cancelled = self.action(web, observer, "read", lot_id=lot)
                self.assertEqual((status, cancelled["closure"]), (200, "cancelled"))
                self.assertEqual(cancelled["delivery"], {"item_id": ITEM, "recipient_id": seller[1], "price": 0})

        with self.world(200) as (web, game):
            (seller,) = self.relogin(web, (seller,))
            self.assertEqual(self.action(web, seller, "close", lot_id=lot), (200, {"lot_id": lot, "closed": False}))
            self.assertEqual(self.action(web, seller, "read", lot_id=lot), (200, cancelled))
            self.assertEqual(self.action(web, seller, "history"), (200, {"sales": []}))
            self.assertEqual(self.action(web, seller, "balance"), (200, {"available": 100}))
            (item,) = self.inventory(web, seller)
            self.assertEqual((item["item_id"], item["quantity"]), (ITEM, 1))
