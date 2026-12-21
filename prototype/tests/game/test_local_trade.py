import sqlite3
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from listeners import running_listeners
from test_local_accounts import OTHER_KEY, together
from test_local_world import TEST_KEY, request

from pwm.api.local_world import LocalWorldServer
from pwm.game.local_campaign import CONTENT

ACCOUNTS = {"sender": TEST_KEY, "recipient": OTHER_KEY, "observer": "local-trade-observer-test-access-key"}


class LocalTradeTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "trade.sqlite3"
        self.now = 2_000
        self.roles = {}
        self.request_number = 0

    @contextmanager
    def serve(self):
        """Run the trading fixture with signed-in characters.

        Yields:
            Control while the trading service is listening.
        """
        with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS) as server:
            server.clock = lambda: self.now
            self.port = server.server_port
            with running_listeners(server):
                self.tokens = {}
                for account, key in ACCOUNTS.items():
                    status, session = request(self.port, "POST", "/session", key)
                    self.assertEqual(status, 201, session)
                    self.tokens[account] = session["token"]
                    if account not in self.roles:
                        self.roles[account] = self.call(account, "POST", "/characters", {"name": account}, status=201)[
                            "id"
                        ]
                    self.call(
                        account,
                        "POST",
                        "/world/enter",
                        {
                            "character_id": self.roles[account],
                            "locale": "EN",
                        },
                    )
                yield

    def call(self, account, method, path, body=None, *, status=200):
        actual, response = request(self.port, method, path, self.tokens.get(account), body)
        self.assertEqual(actual, status, response)
        return response

    def act(self, account, action, target=None, *, key=None, status=200, **extra):
        self.request_number += 1
        body = {
            "character_id": self.roles[account],
            "request_id": key or f"trade-{self.request_number}",
            "action": action,
            "target": target,
            **extra,
        }
        return self.call(account, "POST", "/world/action", body, status=status)

    def world(self, account):
        return self.call(account, "GET", "/world/state")["campaign"]

    def trades(self, account):
        return self.call(account, "GET", "/world/trades")["trades"]

    def gather_reed(self):
        for x in (1, 2, 3):
            self.act("sender", "move", [x, 0, 0])
        self.act("sender", "travel", "field-path")
        self.act("sender", "move", [1, 0, 0])
        return self.act("sender", "gather", "reed-bank")["campaign"]

    def offer(self):
        terms = {"role_id": self.roles["recipient"], "give": "reed", "receive": "tonic"}
        return self.act("sender", "trade_offer", terms, key="offer")["trade"]

    def test_costume_transfer_requires_an_unworn_unique_item_and_drops_the_old_color(self):
        """Keep a wearable unique and role-local when a catalog enables sale and trade."""
        coat = "survey-coat"
        with self.serve():
            for account in ("sender", "recipient"):
                for x in (1, 2, 3):
                    self.act(account, "move", [x, 0, 0])
                self.act(account, "travel", "field-path")
                self.act(account, "buy", coat)
            self.act("sender", "buy", "clothing-dye")
            self.act("sender", "equip", coat)
            self.act("sender", "dye_costume", {"item": coat, "color": "indigo"})

        with patch.dict(CONTENT["items"][coat], sell=1), self.serve():
            terms = {"role_id": self.roles["recipient"], "give": coat, "receive": {"coins": 1}}
            self.assertEqual(self.act("sender", "trade_offer", terms, status=409), {"error": "trade_item_unavailable"})
            self.assertEqual(self.act("sender", "sell", coat, status=409), {"error": "item_not_sellable"})
            self.act("sender", "unequip_costume")
            offer = self.act("sender", "trade_offer", terms)["trade"]["id"]
            self.assertEqual(
                self.act("recipient", "trade_accept", offer, status=409), {"error": "costume_already_owned"}
            )
            self.assertEqual(self.world("sender")["costume_colors"], {coat: "indigo"})
            self.act("recipient", "sell", coat)
            self.act("recipient", "trade_accept", offer)

        with self.serve():
            self.assertNotIn(coat, self.world("sender")["items"])
            self.assertNotIn("costume_colors", self.world("sender"))
            self.assertEqual(self.world("recipient")["items"][coat], 1)
            self.assertNotIn("costume_colors", self.world("recipient"))

    def test_addressed_offer_is_private_and_transfer_survives_restart(self):
        """Settle two normal tutorial inventories once under the agreed terms."""
        with self.serve():
            self.assertEqual(self.gather_reed()["items"], {"tonic": 1, "reed": 1})
            pending = self.offer()
            self.assertEqual(self.offer(), pending)
            self.assertEqual(pending["status"], "pending")
            self.assertEqual(self.trades("sender"), [pending])
            self.assertEqual(self.trades("recipient"), [pending])
            self.assertEqual(self.trades("observer"), [])
            for account in ("sender", "observer"):
                self.act(account, "trade_accept", pending["id"], status=404)
            self.act("observer", "trade_cancel", pending["id"], status=404)
            self.assertEqual(self.world("sender")["items"], {"tonic": 1, "reed": 1})
            self.assertEqual(self.world("recipient")["items"], {"tonic": 1})

        with self.serve():
            self.assertEqual(self.trades("recipient"), [pending])
            sender_before = self.world("sender")
            accepted = self.act("recipient", "trade_accept", pending["id"], key="accept")
            self.assertEqual(accepted["trade"], {**pending, "status": "accepted"})
            self.assertEqual(accepted["campaign"]["items"], {"reed": 1})
            sender_after = self.world("sender")
            self.assertEqual(sender_after["items"], {"tonic": 2})
            self.assertEqual(sender_after["state_version"], sender_before["state_version"] + 1)
            self.assertEqual(
                self.act("sender", "wait", state_version=sender_before["state_version"], status=409),
                {"error": "stale_world_state"},
            )
            for field in ("scene", "position", "quests", "health", "energy", "coins"):
                self.assertEqual(sender_before[field], sender_after[field])

        with self.serve():
            self.assertEqual(self.trades("sender"), [accepted["trade"]])
            self.assertEqual(self.act("recipient", "trade_accept", pending["id"], key="accept"), accepted)
            self.act("recipient", "trade_accept", pending["id"], status=409)
            self.assertEqual(self.world("sender"), sender_after)
            self.assertEqual(self.world("recipient"), accepted["campaign"])

    def test_coins_for_an_item_settle_once_after_reentry(self):
        """Settle a persistent player offer without duplicating either asset on retry."""
        with self.serve():
            terms = {"role_id": self.roles["recipient"], "give": {"coins": 4}, "receive": "tonic"}
            offer = self.act("sender", "trade_offer", terms, key="offer-coins")["trade"]
            self.assertEqual(offer["give"], terms["give"])
            self.assertEqual(offer["receive"], terms["receive"])
            self.assertEqual(self.trades("observer"), [])
            self.assertEqual([self.world(role)["coins"] for role in ("sender", "recipient")], [5, 5])

        with self.serve():
            self.assertEqual(self.trades("recipient"), [offer])
            self.act("observer", "trade_accept", offer["id"], status=404)
            receipt = self.act("recipient", "trade_accept", offer["id"], key="accept-coins")
            self.assertEqual(receipt["trade"], {**offer, "status": "accepted"})

        with self.serve():
            self.assertEqual(self.act("recipient", "trade_accept", offer["id"], key="accept-coins"), receipt)
            sender, recipient = (self.world(role) for role in ("sender", "recipient"))
            self.assertEqual((sender["coins"], recipient["coins"]), (1, 9))
            self.assertEqual((sender["items"], recipient["items"]), ({"tonic": 2}, {}))

    def test_coin_terms_reject_invalid_amounts_and_preserve_unpaid_offers(self):
        """Leave the two roles' assets intact after insufficient funds and cancellation."""
        with self.serve():
            role_id = self.roles["recipient"]
            for give, receive in (
                ({"coins": True}, "tonic"),
                ({"coins": 0}, "tonic"),
                ({"coins": -1}, "tonic"),
                ({"coins": 1}, {"coins": 2}),
            ):
                with self.subTest(give=give, receive=receive):
                    terms = {"role_id": role_id, "give": give, "receive": receive}
                    self.act("sender", "trade_offer", terms, status=400)
            before = {role: self.world(role) for role in ("sender", "recipient")}
            self.act(
                "sender",
                "trade_offer",
                {
                    "role_id": role_id,
                    "give": {"coins": 6},
                    "receive": "tonic",
                },
                status=409,
            )
            terms = {"role_id": role_id, "give": "tonic", "receive": {"coins": 6}}
            offer = self.act("sender", "trade_offer", terms)["trade"]
            self.assertEqual(offer["receive"], terms["receive"])
            self.act("recipient", "trade_accept", offer["id"], status=409)
            self.assertEqual(self.trades("sender"), [offer])

        with self.serve():
            cancelled = self.act("sender", "trade_cancel", offer["id"])["trade"]
            self.assertEqual(cancelled, {**offer, "status": "cancelled"})
            self.assertEqual(self.trades("recipient"), [cancelled])
            for role, expected in before.items():
                current = self.world(role)
                self.assertEqual((current["coins"], current["items"]), (expected["coins"], expected["items"]))

            funded = self.act("sender", "trade_offer", {**terms, "receive": {"coins": 3}})["trade"]
            settled = self.act("recipient", "trade_accept", funded["id"])["trade"]
            self.assertEqual(settled, {**funded, "status": "accepted"})
            sender, recipient = (self.world(role) for role in ("sender", "recipient"))
            self.assertEqual((sender["coins"], recipient["coins"]), (8, 2))
            self.assertEqual((sender["items"], recipient["items"]), ({}, {"tonic": 2}))

    def test_spent_offer_fails_then_expires_without_a_transfer(self):
        """Keep both bags intact when one promised item is gone or time expires."""
        with self.serve():
            self.gather_reed()
            pending = self.offer()
            self.act("sender", "move", [0, 0, 0])
            self.act("sender", "sell", "reed")
            before = {account: self.world(account) for account in ("sender", "recipient")}
            self.assertEqual(
                self.act("recipient", "trade_accept", pending["id"], status=409), {"error": "trade_item_unavailable"}
            )
            self.assertEqual(self.trades("recipient"), [pending])
            self.now = pending["expires_at"]
            self.assertEqual(self.trades("recipient"), [{**pending, "status": "expired"}])
            self.assertEqual(
                self.act("recipient", "trade_accept", pending["id"], status=409), {"error": "trade_closed"}
            )
            self.assertEqual({account: self.world(account) for account in before}, before)

    def test_recipient_can_cancel_as_instance_expires_while_sender_is_signed_out(self):
        """Keep the cancellation and the expired instance outcome across a restart."""
        with self.serve():
            terms = {"role_id": self.roles["recipient"], "give": {"coins": 4}, "receive": "tonic"}
            pending = self.act("sender", "trade_offer", terms, key="offer-before-logout")["trade"]
            self.call("sender", "DELETE", "/session")
            self.act("recipient", "wait")
            deadline = self.now + 1
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute(
                    """
                    UPDATE campaign_state SET state = json_set(
                        state, '$.scene', 'lab-vault', '$.instance', json_object(
                            'id', 'trade-vault', 'phase', 'warden', 'status', 'active', 'deadline', ?,
                            'return_to', json_object('scene', 'lab-entry', 'position', json_array(0, 0))))
                    WHERE character_id = ?
                """,
                    (deadline, self.roles["recipient"]),
                )
            self.now = deadline
            receipt = self.act("recipient", "trade_cancel", pending["id"], key="cancel-at-timeout")
            self.assertEqual(receipt["event"], "trade_cancel")
            self.assertEqual(receipt["trade"], {**pending, "status": "cancelled"})
            self.assertIsNone(receipt["campaign"]["instance"])
            self.assertEqual(receipt["campaign"]["scene"], "lab-entry")
            self.assertEqual(receipt["campaign"]["last_instance"], {"id": "trade-vault", "status": "timeout"})

        with self.serve():
            self.assertEqual(self.act("recipient", "trade_cancel", pending["id"], key="cancel-at-timeout"), receipt)
            replayed = self.act("sender", "trade_offer", terms, key="offer-before-logout")["trade"]
            self.assertEqual(replayed["id"], pending["id"])
            self.assertEqual(self.trades("sender"), [receipt["trade"]])
            self.assertEqual(self.trades("recipient"), [receipt["trade"]])
            self.assertEqual(
                self.act("recipient", "trade_accept", pending["id"], status=409), {"error": "trade_closed"}
            )
            sender, recipient = (self.world(role) for role in ("sender", "recipient"))
            self.assertEqual((sender["coins"], sender["items"]), (5, {"tonic": 1}))
            self.assertEqual(recipient, receipt["campaign"])
            self.assertEqual((recipient["coins"], recipient["items"]), (5, {"tonic": 1}))

    def test_concurrent_accept_and_cancel_have_one_outcome(self):
        """Serialize both accounts' decisions with the transfer of both items."""
        with self.serve():
            self.gather_reed()
            pending = self.offer()

            def decide(account, action):
                return request(
                    self.port,
                    "POST",
                    "/world/action",
                    self.tokens[account],
                    {
                        "character_id": self.roles[account],
                        "request_id": action,
                        "action": action,
                        "target": pending["id"],
                    },
                )

            results = together(lambda: decide("recipient", "trade_accept"), lambda: decide("sender", "trade_cancel"))
            self.assertEqual(sorted(status for status, _ in results), [200, 409])
            outcome = next(response["trade"] for status, response in results if status == 200)
            self.assertEqual(self.trades("sender"), [outcome])
            self.assertEqual(self.trades("recipient"), [outcome])
            bags = [self.world(account)["items"] for account in ("sender", "recipient")]
            if outcome["status"] == "accepted":
                self.assertEqual(bags, [{"tonic": 2}, {"reed": 1}])
            else:
                self.assertEqual(outcome["status"], "cancelled")
                self.assertEqual(bags, [{"tonic": 1, "reed": 1}, {"tonic": 1}])

    def test_failed_recipient_write_rolls_back_both_inventories_and_the_decision(self):
        """Retry the same acceptance after a failed second inventory write."""
        with self.serve():
            self.gather_reed()
            self.act("recipient", "wait")
            pending = self.offer()
            before = {account: self.world(account) for account in ("sender", "recipient")}
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_recipient_trade_state BEFORE UPDATE ON campaign_state
                    WHEN NEW.character_id = (SELECT id FROM characters WHERE name = 'recipient')
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.act("recipient", "trade_accept", pending["id"], key="retry", status=503),
                {"error": "storage_unavailable"},
            )
            self.assertEqual({account: self.world(account) for account in before}, before)
            self.assertEqual(self.trades("sender"), [pending])
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_recipient_trade_state")
            accepted = self.act("recipient", "trade_accept", pending["id"], key="retry")
            self.assertEqual(accepted["campaign"]["items"], {"reed": 1})
            self.assertEqual(self.world("sender")["items"], {"tonic": 2})
            self.assertEqual(self.trades("sender"), [{**pending, "status": "accepted"}])

    def test_bundle_settles_original_quantities_after_recipient_acquires_the_requested_item(self):
        """Exchange two item types and coins using the original offer and one receipt."""
        with self.serve():
            self.gather_reed()
            self.act("sender", "move", [0, 0, 0])
            self.act("sender", "buy", "tonic")
            terms = {
                "role_id": self.roles["recipient"],
                "give": {"items": {"tonic": 2, "reed": 1}, "coins": 1},
                "receive": "fiber",
            }
            pending = self.act("sender", "trade_offer", terms, key="offer-bundle")["trade"]
            self.assertEqual(pending["give"], terms["give"])
            self.assertEqual(pending["receive"], "fiber")
            before = {account: self.world(account) for account in ("sender", "recipient")}
            self.assertEqual(
                self.act("recipient", "trade_accept", pending["id"], key="accept-bundle", status=409),
                {"error": "trade_item_unavailable"},
            )
            self.assertEqual({account: self.world(account) for account in before}, before)
            self.assertEqual(self.trades("recipient"), [pending])

            self.act("recipient", "talk", "lab-guide")
            self.act("recipient", "recipe_learn", "reed-cord")
            for x in (1, 2, 3):
                self.act("recipient", "move", [x, 0, 0])
            self.act("recipient", "travel", "field-path")
            self.act("recipient", "move", [1, 0, 0])
            self.act("recipient", "gather", "reed-bank")
            self.act("recipient", "recipe_make", "reed-cord")

        with self.serve():
            self.assertEqual(self.trades("recipient"), [pending])
            replay_terms = {**terms, "give": {"coins": 1, "items": {"reed": 1, "tonic": 2}}}
            self.assertEqual(self.act("sender", "trade_offer", replay_terms, key="offer-bundle")["trade"], pending)
            receipt = self.act("recipient", "trade_accept", pending["id"], key="accept-bundle")
            self.assertEqual(receipt["trade"], {**pending, "status": "accepted"})
            sender, recipient = (self.world(role) for role in ("sender", "recipient"))
            self.assertEqual((sender["items"], sender["coins"]), ({"fiber": 1}, 1))
            self.assertEqual((recipient["items"], recipient["coins"]), ({"tonic": 3, "reed": 1}, 3))

        with self.serve():
            self.assertEqual(self.act("recipient", "trade_accept", pending["id"], key="accept-bundle"), receipt)
            self.assertEqual((self.world("sender"), self.world("recipient")), (sender, recipient))

    def test_bundle_acceptance_cannot_fund_its_reverse_side_with_incoming_assets(self):
        """Check each participant's original balances and leave a refused bundle intact."""
        with self.serve():
            give = {"items": {"tonic": 1}, "coins": 2}
            for receive, error in (
                ({"items": {"tonic": 2}}, "trade_item_unavailable"),
                ({"items": {"tonic": 1}, "coins": 6}, "trade_coins_unavailable"),
            ):
                with self.subTest(receive=receive):
                    terms = {"role_id": self.roles["recipient"], "give": give, "receive": receive}
                    pending = self.act("sender", "trade_offer", terms)["trade"]
                    before = {account: self.world(account) for account in ("sender", "recipient")}
                    self.assertEqual(self.act("recipient", "trade_accept", pending["id"], status=409), {"error": error})
                    self.assertEqual({account: self.world(account) for account in before}, before)
                    self.assertEqual(self.trades("recipient")[0], pending)

                    if error == "trade_item_unavailable":
                        cancelled = self.act("recipient", "trade_cancel", pending["id"])["trade"]
                        self.assertEqual(cancelled, {**pending, "status": "cancelled"})
                    else:
                        self.now = pending["expires_at"]
                        self.assertEqual(self.trades("recipient")[0], {**pending, "status": "expired"})
                        self.assertEqual(
                            self.act("recipient", "trade_accept", pending["id"], status=409), {"error": "trade_closed"}
                        )
                    for account, original in before.items():
                        current = self.world(account)
                        self.assertEqual((current["items"], current["coins"]), (original["items"], original["coins"]))

    def test_bundle_requires_positive_quantities_of_tradable_items(self):
        """Reject ill-formed, unknown, and non-tradable bundle entries at offer creation."""
        with self.serve():
            for give in (
                {"items": {}},
                {"items": []},
                {"items": {"tonic": 0}},
                {"items": {"tonic": -1}},
                {"items": {"tonic": True}},
                {"items": {"tonic": 2**63}},
                {"items": {"unknown": 1}},
                {"items": {"copper-tool": 1}},
                {"items": {"tonic": 1}, "coins": 0},
                {"items": {"tonic": 1}, "label": "supplies"},
                {"items": {"tonic": 1}},
            ):
                with self.subTest(give=give):
                    terms = {"role_id": self.roles["recipient"], "give": give, "receive": "tonic"}
                    self.assertEqual(self.act("sender", "trade_offer", terms, status=400), {"error": "invalid_target"})
            self.assertEqual(self.trades("sender"), [])
