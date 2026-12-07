from contextlib import contextmanager
from pathlib import Path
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

    @contextmanager
    def serve(self):
        with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS) as server:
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

    def test_requires_recipient_acceptance_and_persists_friendship_until_removal(self):
        """Keep invitations private and preserve only authorized relationship changes."""
        empty = {"friends": [], "incoming": [], "outgoing": []}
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
            self.assertEqual(self.friends(inviter), {"friends": [], "incoming": [], "outgoing": [invited_role]})
            self.assertEqual(self.friends(invited), {"friends": [], "incoming": [inviter_role], "outgoing": []})
            self.assertEqual(self.act(inviter, "remove", invited_role["id"]),
                             {"friends": [], "incoming": [], "outgoing": []})
            self.assertEqual(self.friends(invited), {"friends": [], "incoming": [], "outgoing": []})
