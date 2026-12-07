from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from local_world import LocalWorldServer
from test_local_accounts import OTHER_KEY, together
from test_local_world import TEST_KEY, request


ACCOUNTS = {"first": TEST_KEY, "second": OTHER_KEY, "outsider": "outsider-key-for-round-tests-only"}
ROUTE = "/world/round"


class LocalRoundTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "round.sqlite3"
        self.now = 10_000

    @contextmanager
    def serve(self):
        with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS) as server:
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

    def rounds(self, account):
        return self.call("GET", ROUTE, self.tokens[account])["rounds"]

    def act(self, account, action, *, status=200, **details):
        return self.call("POST", ROUTE, self.tokens[account], {"action": action, **details}, status=status)

    def test_round_closes_at_the_deadline_and_preserves_a_private_winner_after_restart(self):
        """Score once before the deadline and preserve the winner across a restart."""
        with self.serve():
            self.assertEqual(self.call("GET", ROUTE, status=401), {"error": "session_required"})
            roles = {account: self.enter(account) for account in ACCOUNTS}
            pending = self.act("first", "invite", target=roles["second"]["id"], status=201)["round"]
            round_id = pending["id"]
            self.assertEqual((pending["status"], pending["deadline"], pending["marker"]), ("pending", None, None))
            self.assertEqual(self.rounds("second"), [pending])
            self.assertEqual(self.rounds("outsider"), [])
            self.assertEqual(self.act("first", "accept", round_id=round_id, status=404),
                             {"error": "round_invitation_not_found"})
            self.assertEqual(self.act("outsider", "accept", round_id=round_id, status=404),
                             {"error": "round_not_found"})
            self.now += 5
            started = self.act("second", "accept", round_id=round_id)["round"]
            self.assertEqual((started["status"], started["deadline"], started["remaining"]),
                             ("active", 10_035, 30))
            marker = started["marker"]
            self.assertIsInstance(marker, str)
            self.assertEqual(self.rounds("first"), [started])
            self.assertEqual(self.act("first", "score", round_id=round_id, marker=marker, points=10, status=400),
                             {"error": "invalid_round_event"})
            self.assertEqual(self.act("first", "score", round_id=round_id, marker="other", status=404),
                             {"error": "round_marker_not_found"})
            self.assertEqual(self.rounds("first"), [started])
            self.now = started["deadline"] - 1
            self.assertEqual(self.act("second", "accept", round_id=round_id, status=404),
                             {"error": "round_invitation_not_found"})
            scored = self.act("first", "score", round_id=round_id, marker=marker)["round"]
            points = [{"character_id": roles["first"]["id"], "score": 1},
                      {"character_id": roles["second"]["id"], "score": 0}]
            self.assertEqual((scored["players"], scored["remaining"], scored["result"]), (points, 1, None))
            self.assertEqual(self.act("first", "score", round_id=round_id, marker=marker, status=409),
                             {"error": "round_already_scored"})

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.now = started["deadline"]
            self.assertEqual(self.act("second", "score", round_id=round_id, marker=marker, status=409),
                             {"error": "round_finished"})
            finished, = self.rounds("first")
            self.assertEqual((finished["players"], finished["status"], finished["remaining"]),
                             (points, "finished", 0))
            self.assertEqual(finished["result"], {"winner_id": roles["first"]["id"], "draw": False})
            self.assertEqual(self.rounds("second"), [finished])
            self.assertEqual(self.rounds("outsider"), [])
            self.assertEqual(self.act("outsider", "score", round_id=round_id, marker=marker, status=404),
                             {"error": "round_not_found"})

        with self.serve():
            self.enter("first", roles["first"])
            self.now = started["deadline"] - 1
            self.assertEqual(self.rounds("first"), [finished])

    def test_equal_scores_produce_one_draw(self):
        """Return the same final draw to both scoring participants."""
        with self.serve():
            self.enter("first")
            second = self.enter("second")
            round_id = self.act("first", "invite", target=second["id"], status=201)["round"]["id"]
            started = self.act("second", "accept", round_id=round_id)["round"]
            together(
                lambda: self.act("first", "score", round_id=round_id, marker=started["marker"]),
                lambda: self.act("second", "score", round_id=round_id, marker=started["marker"]),
            )
            self.now = started["deadline"]
            final, = self.rounds("second")
            self.assertEqual([player["score"] for player in final["players"]], [1, 1])
            self.assertEqual(final["result"], {"winner_id": None, "draw": True})
            self.assertEqual(self.rounds("first"), [final])
