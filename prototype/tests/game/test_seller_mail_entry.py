"""Keep committed market payout notifications ordered during role entry."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.fixture_fields import integer, scalar_fields

from pwm.game import global_market
from pwm.game.global_game import GameHandler
from pwm.game.global_inventory import load_bag
from pwm.game.global_mail import inbox


class SellerMailEntryTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    market_world = fixture.GlobalGameTest.market_world
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_seller_payout_during_entry_is_announced_once(self):
        """Publish one payout committed on either side of the initial inbox read."""
        for before_read in (False, True):
            with self.subTest(before_read=before_read):
                self.database = self.directory / f"payout-{before_read}.sqlite3"
                self.check_seller_payout_during_entry(before_read)

    def check_seller_payout_during_entry(self, before_read):
        """Settle a sale during entry, switch roles, and claim the saved payout.

        Args:
            before_read: Commit prior to the initial inbox snapshot.
        """
        now = 1_800_000_000
        with patch("pwm.game.global_game.time", return_value=now), self.market_world() as (web, game):
            appearance = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}
            seller = game.create_role("local", "MailEntrySeller", appearance, [42, 131])["id"]
            sibling = game.create_role("local", "MailEntrySibling", appearance, [42, 131])["id"]
            buyer = game.create_role("second", "MailEntryBuyer", appearance, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", seller, 2301, 2))
            with web.transaction(write=True) as db:
                market = global_market.open_market(db, seller, "Supply", quota=60)
                (stack,) = load_bag(db, seller).values()
                listing = global_market.reserve(db, game.market.catalog, seller, stack.guid, 100, 2, now).lot
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            paused, release, sold = Event(), Event(), Event()
            payout = []
            sync = GameHandler.sync_mail

            def pause_mail(handler):
                """Pause at the selected point in the initial inbox sync.

                Args:
                    handler: Seller connection being entered.
                """
                if not before_read:
                    sync(handler)
                if handler.role_id == seller and not paused.is_set():
                    paused.set()
                    if not release.wait(5):
                        raise TimeoutError("Test did not release the mail snapshot")
                if before_read:
                    sync(handler)

            def buy():
                """Commit the authored sale and perform the ordinary post-commit notification."""
                owner, result = global_market.purchase_from_engine(
                    web.account_store, game.market.catalog, buyer, market.id, listing.guid, 2, now
                )
                self.assertEqual(owner, seller)
                self.assertEqual(result.payout.bound_ingots, 180)
                payout.append(result.payout)
                sold.set()
                game.notify_market_seller(result.payout, now)

            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, seller))
                self.take(client, 12354)
                self.read_scene(client, seller, config={587: 0, 2147: 1})
                with patch.object(GameHandler, "sync_mail", pause_mail), ThreadPoolExecutor(1) as pool:
                    client.send(10276, integer(1, 1))
                    try:
                        self.assertTrue(paused.wait(3))
                        completed = pool.submit(buy)
                        self.assertTrue(sold.wait(3))
                        with web.transaction() as db:
                            self.assertEqual(inbox(db, seller, now), payout)
                    finally:
                        release.set()
                    completed.result(timeout=5)
                    published = [
                        dict(scalar_fields(body))[1] for command, body in self.replies(client) if command == 10041
                    ]
                self.assertEqual(published, [payout[0].guid], published)

                def select(role):
                    """Select a role on the existing connection.

                    Args:
                        role: Character selected for the next scene.

                    Returns:
                        Mail GUIDs in the scene's initial inbox.
                    """
                    client.send(11386, integer(1, 2))
                    self.take(client, 12737)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.read_scene(client, role, config={587: 0, 2147: 1})
                    client.send(10276, integer(1, 1))
                    return [dict(scalar_fields(body))[1] for command, body in self.replies(client) if command == 10041]

                self.assertEqual(select(sibling), [])
                game.notify_market_seller(payout[0], now)
                self.assertFalse(any(command == 10041 for command, _ in self.replies(client)))
                self.assertEqual(select(seller), [payout[0].guid])
                client.send(10210, integer(1, 1) + integer(2, payout[0].guid))
                self.assertEqual(self.take(client, 12432), {1: seller, 51: 180})
                self.assertEqual(self.take(client, 10041)[19], 1)
                client.send(10210, integer(1, 0) + integer(2, payout[0].guid))
                self.assertEqual(self.take(client, 12524), {1: payout[0].guid})
                game.notify_market_seller(payout[0], now)
                self.assertFalse(any(command == 10041 for command, _ in self.replies(client)))
                self.assertEqual(select(seller), [])
                game.notify_market_seller(payout[0], now)
                self.assertFalse(any(command == 10041 for command, _ in self.replies(client)))
                with web.transaction() as db:
                    self.assertEqual(inbox(db, seller, now), [])
