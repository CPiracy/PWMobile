"""Exercise trading and mailbox deadlines against the same controlled world clock."""

import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.fixture_fields import integer, scalar_fields

from pwm.db import resale
from pwm.events import RequestDiagnostics
from pwm.game import global_auction, global_market
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_mail import DAY, Mail, deliver, inbox
from pwm.game.global_shop import BOUND_INGOTS, wallet_balance

WALL_TIME = 1_800_000_000
APPEARANCE = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}


class TradeMailClockTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    market_world = fixture.GlobalGameTest.market_world
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    @contextmanager
    def enter(self, web, game, key, role, *, auction=False):
        """Enter the chosen role and collect the initial mailbox.

        Args:
            web: The local world hosting storage and account sessions.
            game: Server listener for the local world.
            key: Account key supplied by the test fixture.
            role: Stored character ID.
            auction: Whether the auction configuration is enabled.

        Yields:
            The connected client and initial mail packets keyed by GUID.
        """
        _, ticket = self.ticket(web, key)
        with self.connect(game, ticket) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            config = {587: 0, 2147: 1} | ({485: 1} if auction else {})
            self.read_scene(client, role, config=config)
            client.send(10276, integer(1, 1))
            letters = [dict(scalar_fields(body)) for command, body in self.replies(client) if command == 10041]
            yield client, {letter[1]: letter for letter in letters}

    def test_return_is_claimable_after_reconnect_until_world_expiry(self):
        """Return a listing to a full inbox and expire it only at its world deadline."""
        bag = {"slots": 2, "items": {"2245": {"max_stack": 10, "bound": False}}}
        auction = {
            "items": [2245],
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
        service = GlobalGameServer.service_actions
        with (
            patch("pwm.game.global_game.time", return_value=WALL_TIME),
            patch.object(GlobalGameServer, "service_actions", return_value=None),
            self.serve(bag=bag, auction=auction) as (web, game),
        ):
            now = 100
            web.clock = lambda: now
            role = game.create_role("local", "ClockSeller", APPEARANCE, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", role, 2245, 2))
            with web.transaction(write=True) as db:
                for guid in range(10, 60):
                    deliver(db, Mail(guid, role, "Fixture", "Seed", now - 1))
                (stack,) = load_bag(db, role).values()
                self.assertIsNotNone(global_auction.list_stack(db, game.auction, role, stack.guid, 10, 30, now))
                (lot,) = global_auction.owned_lots(db, role)
            now += 1
            with self.enter(web, game, fixture.TEST_KEY, role, auction=True) as (client, initial):
                self.assertEqual(len(initial), 50)
                client.send(10280, integer(1, global_auction.LOT_GUID_BASE + lot["id"]))
                guid = self.take(client, 10041)[1]
                self.replies(client)
                with web.transaction() as db:
                    (letter,) = [mail for mail in inbox(db, role, now) if mail.guid == guid]
                    self.assertEqual((letter.sent_at, letter.expires_at), (now, now + 10 * DAY))
            with self.enter(web, game, fixture.TEST_KEY, role, auction=True) as (client, initial):
                self.assertIn(guid, initial)
                claim = integer(1, 1) + integer(2, guid)
                client.send(10210, claim)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 2)
                self.assertEqual(self.take(client, 10041)[19], 1)
                client.send(10210, claim)
                self.assertEqual(self.replies(client), [])
                now = letter.expires_at - 1
                game.next_heartbeat = 0
                service(game)
                self.assertNotIn(12524, [command for command, _ in self.replies(client)])
                now += 1
                game.next_heartbeat = 0
                service(game)
                self.assertEqual(self.take(client, 12524), {1: guid})
                self.replies(client)
            with self.enter(web, game, fixture.TEST_KEY, role, auction=True) as (_, initial):
                self.assertNotIn(guid, initial)
                with web.transaction() as db:
                    self.assertEqual([stack.quantity for stack in load_bag(db, role).values()], [2])

    def test_market_settlement_and_resale_deadline_follow_world_time(self):
        """Persist one delayed payout and preserve a purchase's resale hold after claiming."""
        service = GlobalGameServer.service_actions
        with (
            patch("pwm.game.global_game.time", return_value=WALL_TIME),
            patch.object(GlobalGameServer, "service_actions", return_value=None),
            self.market_world(approval_delay_seconds=60, resale_cooldown_seconds=120) as (web, game),
        ):
            now = 100
            web.clock = lambda: now
            seller = game.create_role("local", "ClockTrader", APPEARANCE, [42, 131])["id"]
            buyer = game.create_role("second", "ClockBuyer", APPEARANCE, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", seller, 2301, 2))
            with web.transaction(write=True) as db:
                market = global_market.open_market(db, seller, "Supply", quota=60)
                (stack,) = load_bag(db, seller).values()
                lot = global_market.reserve(db, game.market.catalog, seller, stack.guid, 100, 2, now).lot
                for guid in range(10, 60):
                    deliver(db, Mail(guid, seller, "Fixture", "Seed", now - 1))
            with self.enter(web, game, fixture.OTHER_KEY, buyer) as (client, _):
                client.send(11762, integer(1, market.id) + integer(2, lot.guid) + integer(3, 2))
                self.take(client, 12432)
                guid = self.take(client, 10041)[1]
                self.replies(client)
                with web.transaction() as db:
                    (letter,) = inbox(db, buyer, now)
                    self.assertEqual(letter.sent_at, now)
                    self.assertEqual(resale.deadline(db, guid, kind="mail"), now + 120)
                client.send(10210, integer(1, 1) + integer(2, guid))
                self.take(client, 10408)
                self.take(client, 10041)
                self.replies(client)
                with web.transaction() as db:
                    (stack,) = load_bag(db, buyer).values()
                    self.assertEqual(resale.deadline(db, stack.guid), now + 120)
            now += 59
            service(game)
            with web.transaction() as db:
                self.assertFalse(any(mail.bound_ingots for mail in inbox(db, seller, now)))
            now += 1
            service(game)
            service(game)
            with self.enter(web, game, fixture.TEST_KEY, seller) as (client, initial):
                (payout,) = [letter for letter in initial.values() if letter.get(12)]
                self.assertEqual(payout[12], 180)
                with web.transaction() as db:
                    (letter,) = [mail for mail in inbox(db, seller, now) if mail.bound_ingots]
                    self.assertEqual((letter.sent_at, letter.expires_at), (now, now + 21 * DAY))
                claim = integer(1, 1) + integer(2, payout[1])
                client.send(10210, claim)
                self.assertEqual(self.take(client, 12432), {1: seller, 51: 180})
                self.take(client, 10041)
                client.send(10210, claim)
                self.assertEqual(self.replies(client), [])
                with web.transaction() as db:
                    self.assertEqual(wallet_balance(db, seller, BOUND_INGOTS, 0), 180)

    def test_market_mutations_recheck_hours_after_acquiring_the_write_transaction(self):
        """Reject queued purchases and withdrawals at the closing boundary."""
        for buying in (False, True):
            with self.subTest(buying=buying):
                self.database = self.directory / f"market-hours-{buying}.db"
                self.check_market_mutation_at_closing(buying)

    def check_market_mutation_at_closing(self, buying):
        """Advance the market clock after acquiring its write transaction.

        Args:
            buying: Attempt a purchase instead of withdrawing the seller's listing.
        """
        with (
            patch.object(GlobalGameServer, "service_actions", return_value=None),
            self.market_world(open_windows=[[1, 2]]) as (web, game),
        ):
            now = 119
            web.clock = lambda: now
            game.request_diagnostics = RequestDiagnostics()
            seller = game.create_role("local", "WindowSeller", APPEARANCE, [42, 131])["id"]
            buyer = game.create_role("second", "WindowBuyer", APPEARANCE, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", seller, 2301, 2))
            with web.transaction(write=True) as db:
                market = global_market.open_market(db, seller, "Supply", quota=60)
                (stack,) = load_bag(db, seller).values()
                listing = global_market.reserve(db, game.market.catalog, seller, stack.guid, 100, 2, now).lot
            transaction = global_market.sale_transaction if buying else web.transaction

            @contextmanager
            def close_window(*args, **kwargs):
                """Enter the existing transaction at the closing boundary.

                Args:
                    *args: Transaction parameters.
                    **kwargs: Transaction options.

                Yields:
                    The borrowed transaction value.
                """
                nonlocal now
                with transaction(*args, **kwargs) as result:
                    if buying or kwargs.get("write"):
                        now = 120
                    yield result

            key, role = (fixture.OTHER_KEY, buyer) if buying else (fixture.TEST_KEY, seller)
            if buying:
                command = 11762
                payload = integer(1, market.id) + integer(2, listing.guid) + integer(3, 2)
                operation = "buy_market_item"
                gate = patch.object(global_market, "sale_transaction", close_window)
            else:
                command = 11689
                payload = integer(1, listing.guid)
                operation = "return_market_item"
                gate = patch.object(web, "transaction", close_window)
            with self.enter(web, game, key, role) as (client, _):
                events = Mock()
                with gate, patch("pwm.events.record", events):
                    client.send(command, payload)
                    self.assertEqual(self.replies(client), [])
                self.assertEqual(now, 120)
                events.assert_called_once_with(
                    "game_request_rejected", operation=operation, result="rejected", reason="market_closed"
                )
                with web.transaction() as db:
                    self.assertEqual(wallet_balance(db, buyer, global_market.GOLD_INGOTS, 300), 300)
                    self.assertEqual(inbox(db, buyer, now), [])
                    self.assertEqual(inbox(db, seller, now), [])
                    self.assertEqual(global_market.active_lot(db, listing.guid), listing)
                now = 24 * 3600 + 60
                client.send(command, payload)
                self.replies(client)
                client.send(command, payload)
                self.replies(client)
                with web.transaction() as db:
                    self.assertIsNone(global_market.active_lot(db, listing.guid))
                    (letter,) = inbox(db, role, now)
                    self.assertEqual((letter.sent_at, letter.quantity), (now, 2))
                    self.assertEqual(wallet_balance(db, buyer, global_market.GOLD_INGOTS, 300), 100 if buying else 300)
                    self.assertEqual(len(inbox(db, seller, now)), 1)
