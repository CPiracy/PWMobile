from contextlib import closing, contextmanager
from pathlib import Path
from sqlite3 import connect
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from local_world import LocalWorldServer
from test_local_accounts import OTHER_KEY, together
from test_local_world import TEST_KEY, request


ACCOUNTS = {"sender": TEST_KEY, "recipient": OTHER_KEY, "outsider": "another-key-for-friend-tests-only"}
ROUTE = "/world/friends"


class LocalFriendsTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "friends.sqlite3"
        self.now = 1_000

    @contextmanager
    def serve(self, proposal_seconds=None):
        """Serve the same database with fresh sessions and a controlled clock.

        Args:
            proposal_seconds: Optional lifetime for new partnership proposals.
        Yields:
            Control to the test while the server accepts requests.
        """
        with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS,
                              partnership_proposal_seconds=proposal_seconds) as server:
            server.clock = lambda: self.now
            self.port = server.server_port
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                self.tokens = {name: self.call("POST", "/session", key, status=201)["token"]
                               for name, key in ACCOUNTS.items()}
                yield
            finally:
                server.shutdown()
                worker.join()

    def call(self, method, path, token=None, body=None, *, status=200):
        actual, response = request(self.port, method, path, token, body)
        self.assertEqual(actual, status, response)
        return response

    def enter(self, account, role=None):
        token = self.tokens[account]
        if role is None:
            role = self.call("POST", "/characters", token, {"name": account}, status=201)
        self.call("POST", "/world/enter", token, {"character_id": role["id"], "locale": "EN"})
        return role

    def friends(self, account):
        return self.call("GET", ROUTE, self.tokens[account])

    def act(self, account, action, target, *, status=200):
        body = {"action": action, "target": target}
        return self.call("POST", ROUTE, self.tokens[account], body, status=status)

    def test_friend_inbox_delivers_one_saved_message_after_restart(self):
        """Recover one private message for the intended role after an offline send."""
        path = "/world/friends/inbox"
        with self.serve():
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate = self.call("POST", "/characters", self.tokens["recipient"], {"name": "Scout"}, status=201)
            self.act("sender", "invite", recipient["id"])
            body = {"recipient_id": recipient["id"], "text": "Meet at the bridge", "request_id": "first"}
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body, status=403),
                             {"error": "friend_message_unavailable"})
            self.act("recipient", "accept", sender["id"])
            self.call("DELETE", "/session", self.tokens["recipient"])
            receipt = self.call("POST", path, self.tokens["sender"], body)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body), receipt)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body | {"text": "Different"}, status=409),
                             {"error": "request_id_reused"})
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), {"messages": []})

        with self.serve():
            for account, role in (("recipient", alternate), ("outsider", outsider)):
                self.enter(account, role)
                self.assertEqual(self.call("GET", path, self.tokens[account]), {"messages": []})
            self.enter("recipient", recipient)
            expected = {"messages": [{"id": receipt["id"], "author": sender, "text": body["text"]}]}
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), expected)
            self.enter("recipient", recipient)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), expected)
            self.enter("sender", sender)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body), receipt)
            self.act("recipient", "block", sender["id"])
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body | {"request_id": "blocked"},
                                       status=403), {"error": "friend_message_unavailable"})
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), {"messages": []})
            self.act("recipient", "unblock", sender["id"])
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), expected)

    def test_friend_message_retry_recovers_only_the_senders_receipt_after_block(self):
        """Recover a committed receipt without delivering a new blocked message."""
        path = "/world/friends/inbox"
        unavailable = {"error": "friend_message_unavailable"}
        empty = {"messages": []}
        with self.serve():
            sender, recipient = (self.enter(account) for account in ("sender", "recipient"))
            alternate = self.call("POST", "/characters", self.tokens["sender"], {"name": "Recorder"}, status=201)
            body = {"recipient_id": recipient["id"], "text": "Meet at noon", "request_id": "meeting"}
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body | {"recipient_id": 6000},
                                       status=403), unavailable)
            self.act("sender", "invite", recipient["id"])
            self.act("recipient", "accept", sender["id"])
            receipt = self.call("POST", path, self.tokens["sender"], body)
            self.act("recipient", "block", sender["id"])

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), empty)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body), receipt)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body | {"text": "Meet at dusk"},
                                       status=409), {"error": "request_id_reused"})
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body | {"request_id": "new"},
                                       status=403), unavailable)
            self.enter("sender", alternate)
            self.enter("outsider")
            for account in ("sender", "outsider"):
                with self.subTest(account=account):
                    self.assertEqual(self.call("POST", path, self.tokens[account], body, status=403), unavailable)
                    self.assertEqual(self.call("GET", path, self.tokens[account]), empty)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), empty)
            self.act("recipient", "unblock", sender["id"])
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]),
                             {"messages": [{"id": receipt["id"], "author": sender, "text": body["text"]}]})
            self.act("recipient", "remove", sender["id"])
            self.enter("sender", sender)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body), receipt)
            self.assertEqual(self.call("POST", path, self.tokens["sender"], body | {"request_id": "new"},
                                       status=403), unavailable)

    def partner(self, account, action=None, target=None, *, status=200):
        """Read or act on a partnership using the account's selected role."""
        method = "GET" if action is None else "POST"
        body = None if action is None else {"action": action, "target": target}
        return self.call(method, "/world/partner", self.tokens.get(account), body, status=status)

    def test_partnership_requires_consent_and_survives_restarts_until_either_role_ends_it(self):
        """Only the invited role may accept, and an ended proposal cannot be replayed."""
        empty = {"partner": None, "incoming": [], "outgoing": []}
        with self.serve():
            self.partner("anonymous", status=401)
            self.partner("sender", status=409)
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            self.act("sender", "invite", recipient["id"])
            self.act("recipient", "accept", sender["id"])
            alternate = self.call("POST", "/characters", self.tokens["sender"], {"name": "Scout"}, status=201)
            self.partner("sender", "propose", alternate["id"], status=404)
            cancelled = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.partner("recipient", "cancel", cancelled["id"], status=404)
            self.assertEqual(self.partner("sender", "cancel", cancelled["id"]), empty)
            declined = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.assertEqual(self.partner("recipient", "decline", declined["id"]), empty)
            offer = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.assertNotEqual(offer["id"], declined["id"])
            self.partner("sender", "accept", offer["id"], status=404)
            self.partner("outsider", "accept", offer["id"], status=404)
            self.assertEqual(self.partner("outsider"), empty)

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.assertEqual(self.partner("recipient")["incoming"], [{"id": offer["id"], "role": sender}])
            self.assertEqual(self.partner("recipient", "accept", offer["id"]),
                             {**empty, "partner": {"id": offer["id"], "role": sender}})

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.assertEqual(self.partner("sender")["partner"], {"id": offer["id"], "role": recipient})
            self.assertEqual(self.partner("sender", "end", offer["id"]), empty)
            self.assertEqual(self.partner("recipient"), empty)
            self.assertEqual(self.friends("sender")["friends"], [recipient])
            renewed = self.partner("recipient", "propose", sender["id"])["outgoing"][0]
            self.partner("sender", "end", offer["id"], status=404)
            self.assertEqual(self.partner("sender")["incoming"], [{"id": renewed["id"], "role": recipient}])

    def test_partnership_accepts_only_one_of_two_concurrent_matches(self):
        """Exclusive partnerships settle only one acceptance in competing requests."""
        with self.serve():
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            first = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            second = self.partner("sender", "propose", outsider["id"])["outgoing"][-1]
            attempts = together(
                lambda: request(self.port, "POST", "/world/partner", self.tokens["recipient"],
                                {"action": "accept", "target": first["id"]}),
                lambda: request(self.port, "POST", "/world/partner", self.tokens["outsider"],
                                {"action": "accept", "target": second["id"]}),
            )
            self.assertCountEqual([status for status, _ in attempts], [200, 404])
            partner = self.partner("sender")["partner"]
            winner = recipient if attempts[0][0] == 200 else outsider
            self.assertEqual(partner["role"], winner)
            self.assertEqual(self.partner("sender")["outgoing"], [])

    def test_partnership_expiry_survives_restart_and_allows_renewal(self):
        """Freeze the original deadline and allow fresh consent after it."""
        empty = {"partner": None, "incoming": [], "outgoing": []}
        missing = {"error": "partnership_not_found"}
        self.now = 1_000.75
        with self.serve(proposal_seconds=10):
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate_sender = self.call("POST", "/characters", self.tokens["sender"],
                                         {"name": "Scout"}, status=201)
            alternate_recipient = self.call("POST", "/characters", self.tokens["recipient"],
                                            {"name": "Guide"}, status=201)
            offer = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.now = 1_010.25
            error = self.partner("recipient", "propose", sender["id"], status=409)
            self.assertEqual(error, {"error": "partnership_proposal_exists"})
            for account, role in (("sender", alternate_sender), ("recipient", alternate_recipient),
                                  ("outsider", outsider)):
                with self.subTest(account=account):
                    self.enter(account, role)
                    self.assertEqual(self.partner(account), empty)
                    self.assertEqual(self.partner(account, "accept", offer["id"], status=404), missing)
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.assertEqual(self.partner("sender")["outgoing"], [offer])
            self.assertEqual(self.partner("recipient")["incoming"], [{"id": offer["id"], "role": sender}])

        self.now = 1_010.75
        with self.serve(proposal_seconds=30):
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.assertEqual(self.partner("recipient", "accept", offer["id"], status=404), missing)
            self.assertEqual(self.partner("recipient", "decline", offer["id"], status=404), missing)
            self.assertEqual(self.partner("sender", "cancel", offer["id"], status=404), missing)
            self.assertEqual(self.partner("sender"), empty)
            self.assertEqual(self.partner("recipient"), empty)
            renewed = self.partner("recipient", "propose", sender["id"])["outgoing"][0]
            self.assertNotEqual(renewed["id"], offer["id"])
            self.assertEqual(self.partner("recipient", "accept", offer["id"], status=404), missing)
            self.assertEqual(self.partner("sender")["incoming"], [{"id": renewed["id"], "role": recipient}])
            self.now = 1_039
            self.assertEqual(self.partner("sender", "accept", renewed["id"])["partner"],
                             {"id": renewed["id"], "role": recipient})

    def test_partnership_accepted_before_expiry_survives_and_removes_competition(self):
        """Accept before the deadline and require new consent for competing offers."""
        empty = {"partner": None, "incoming": [], "outgoing": []}
        with self.serve(proposal_seconds=10):
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            accepted = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.now = 1_005
            competing = self.partner("outsider", "propose", sender["id"])["outgoing"][0]
            self.now = 1_009
            self.assertEqual(self.partner("recipient", "accept", accepted["id"])["partner"],
                             {"id": accepted["id"], "role": sender})
            self.assertEqual(self.partner("outsider"), empty)
            self.assertEqual(self.partner("sender", "accept", competing["id"], status=404),
                             {"error": "partnership_not_found"})
        self.now = 1_030
        with self.serve():
            for account, role in zip(ACCOUNTS, (sender, recipient, outsider)):
                self.enter(account, role)
            self.assertEqual(self.partner("sender")["partner"], accepted)
            self.assertEqual(self.partner("recipient", "end", accepted["id"]), empty)
            renewed = self.partner("outsider", "propose", sender["id"])["outgoing"][0]
            self.assertNotEqual(renewed["id"], competing["id"])
            self.assertEqual(self.partner("sender", "accept", renewed["id"])["partner"],
                             {"id": renewed["id"], "role": outsider})

    def test_partnership_preserves_legacy_pending_and_accepted_rows(self):
        """Load a legacy schema without expiring pending or accepted rows."""
        with self.serve():
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate = self.call("POST", "/characters", self.tokens["recipient"],
                                  {"name": "Guide"}, status=201)
            accepted = self.partner("sender", "propose", recipient["id"])["outgoing"][0]
            self.partner("recipient", "accept", accepted["id"])
            pending = self.partner("outsider", "propose", alternate["id"])["outgoing"][0]
        with closing(connect(self.database)) as database, database:
            columns = {row[1] for row in database.execute("PRAGMA table_info(local_partnerships)")}
            if "expires_at" in columns:
                database.execute("ALTER TABLE local_partnerships DROP COLUMN expires_at")

        self.now = 10_000
        with self.serve(proposal_seconds=10):
            self.enter("sender", sender)
            self.assertEqual(self.partner("sender")["partner"], accepted)
            self.enter("recipient", alternate)
            self.assertEqual(self.partner("recipient")["incoming"], [{"id": pending["id"], "role": outsider}])
            self.assertEqual(self.partner("recipient", "accept", pending["id"])["partner"],
                             {"id": pending["id"], "role": outsider})

    def test_presence_includes_only_accepted_friends_with_their_role_selected(self):
        """Track the active role through invitations, selection, logout and restart."""
        path = "/world/friends/presence"
        empty = {"online": []}
        with self.serve():
            self.assertEqual(self.call("GET", path, status=401), {"error": "session_required"})
            self.assertEqual(self.call("GET", path, self.tokens["sender"], status=409),
                             {"error": "enter_world_first"})
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate = self.call("POST", "/characters", self.tokens["sender"], {"name": "Scout"}, status=201)
            self.act("sender", "invite", recipient["id"])
            for name in ACCOUNTS:
                self.assertEqual(self.call("GET", path, self.tokens[name]), empty)

            self.act("recipient", "accept", sender["id"])
            views = together(
                lambda: request(self.port, "GET", path, self.tokens["sender"]),
                lambda: request(self.port, "GET", path, self.tokens["recipient"]),
            )
            self.assertEqual(views, ((200, {"online": [recipient]}), (200, {"online": [sender]})))
            self.assertEqual(self.call("GET", path, self.tokens["outsider"]), empty)

            self.enter("sender", alternate)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), empty)
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), empty)
            self.enter("sender", sender)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), {"online": [sender]})
            self.call("DELETE", "/session", self.tokens["recipient"])
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), empty)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"], status=401),
                             {"error": "session_required"})

        with self.serve():
            self.enter("sender", sender)
            self.enter("outsider", outsider)
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), empty)
            self.enter("recipient", recipient)
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), {"online": [recipient]})
            self.act("recipient", "remove", sender["id"])
            self.assertEqual(self.call("GET", path, self.tokens["sender"]), empty)
            self.assertEqual(self.call("GET", path, self.tokens["recipient"]), empty)

    def test_requires_recipient_acceptance_and_persists_friendship_until_removal(self):
        """Keep invitations private and preserve only authorized relationship changes."""
        empty = {"friends": [], "incoming": [], "outgoing": [], "blocked": []}
        with self.serve():
            self.assertEqual(self.call("GET", ROUTE, status=401), {"error": "session_required"})
            self.assertEqual(self.call("GET", ROUTE, self.tokens["sender"], status=409),
                             {"error": "enter_world_first"})
            sender, recipient, outsider = (self.enter(account) for account in ACCOUNTS)
            alternate = self.call("POST", "/characters", self.tokens["sender"], {"name": "Scout"}, status=201)
            self.assertEqual(self.act("sender", "unknown", recipient["id"], status=400),
                             {"error": "invalid_friend_action"})
            for target in (False, 0, sender["id"], 2**63):
                with self.subTest(target=target):
                    self.assertEqual(self.act("sender", "invite", target, status=400),
                                     {"error": "invalid_friend_target"})
            for target in (alternate["id"], 6000):
                with self.subTest(target=target):
                    self.assertEqual(self.act("sender", "invite", target, status=404),
                                     {"error": "character_not_found"})

            pending_out = {**empty, "outgoing": [recipient]}
            pending_in = {**empty, "incoming": [sender]}
            self.assertEqual(self.act("sender", "invite", recipient["id"]), pending_out)
            self.assertEqual(self.friends("recipient"), pending_in)
            self.assertEqual(self.act("sender", "invite", recipient["id"], status=409),
                             {"error": "friendship_exists"})
            self.assertEqual(self.act("recipient", "invite", sender["id"], status=409),
                             {"error": "friendship_exists"})
            self.assertEqual(self.act("sender", "accept", recipient["id"], status=404),
                             {"error": "friendship_not_found"})
            for action in ("accept", "remove"):
                self.assertEqual(self.act("outsider", action, sender["id"], status=404),
                                 {"error": "friendship_not_found"})
            self.assertEqual(self.friends("sender"), pending_out)
            self.assertEqual(self.friends("recipient"), pending_in)
            self.assertEqual(self.friends("outsider"), empty)
            self.enter("sender", alternate)
            self.assertEqual(self.friends("sender"), empty)

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.enter("outsider", outsider)
            self.assertEqual(self.friends("recipient"), pending_in)
            self.assertEqual(self.act("recipient", "accept", sender["id"]), {**empty, "friends": [sender]})
            self.assertEqual(self.friends("sender"), {**empty, "friends": [recipient]})
            self.assertEqual(self.friends("outsider"), empty)

        with self.serve():
            self.enter("sender", sender)
            self.enter("recipient", recipient)
            self.enter("outsider", outsider)
            self.assertEqual(self.act("outsider", "remove", sender["id"], status=404),
                             {"error": "friendship_not_found"})
            self.assertEqual(self.friends("recipient"), {**empty, "friends": [sender]})
            self.assertEqual(self.friends("sender"), {**empty, "friends": [recipient]})
            self.assertEqual(self.act("recipient", "remove", sender["id"]), empty)
            self.assertEqual(self.friends("sender"), empty)

    def test_concurrent_reciprocal_invitations_leave_one_pending_relationship(self):
        """Keep one invite when both characters request friendship at once."""
        with self.serve():
            sender = self.enter("sender")
            recipient = self.enter("recipient")
            responses = together(
                lambda: request(self.port, "POST", ROUTE, self.tokens["sender"],
                                {"action": "invite", "target": recipient["id"]}),
                lambda: request(self.port, "POST", ROUTE, self.tokens["recipient"],
                                {"action": "invite", "target": sender["id"]}),
            )
            self.assertEqual(sorted(status for status, _ in responses), [200, 409])
            if responses[0][0] == 200:
                inviter, invited = "sender", "recipient"
                inviter_role, invited_role = sender, recipient
            else:
                inviter, invited = "recipient", "sender"
                inviter_role, invited_role = recipient, sender
            empty = {"friends": [], "incoming": [], "outgoing": [], "blocked": []}
            self.assertEqual(self.friends(inviter), {**empty, "outgoing": [invited_role]})
            self.assertEqual(self.friends(invited), {**empty, "incoming": [inviter_role]})
            self.assertEqual(self.act(inviter, "remove", invited_role["id"]),
                             empty)
            self.assertEqual(self.friends(invited), empty)
