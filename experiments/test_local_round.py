from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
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

        with closing(sqlite3.connect(self.database)) as database:
            database.execute("ALTER TABLE local_rounds DROP COLUMN finish_on_marker")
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
            self.assertEqual(self.rounds("first")[0]["status"], "active")
            self.now = started["deadline"]
            final, = self.rounds("second")
            self.assertEqual([player["score"] for player in final["players"]], [1, 1])
            self.assertEqual(final["result"], {"winner_id": None, "draw": True})
            self.assertEqual(self.rounds("first"), [final])

    def test_first_marker_settles_one_winner_and_restores_the_same_result_after_restart(self):
        """Settle one valid early marker and keep the result private and durable."""
        with self.serve():
            roles = {account: self.enter(account) for account in ACCOUNTS}
            target = roles["second"]["id"]
            pending = self.act("first", "invite", target=target, finish_on_marker=True, status=201)["round"]
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            mark = {"round_id": started["id"], "marker": started["marker"]}
            self.assertEqual(self.act("first", "score", **(mark | {"marker": "other"}), status=404),
                             {"error": "round_marker_not_found"})
            self.assertEqual(self.act("outsider", "score", **mark, status=404), {"error": "round_not_found"})
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("""
                    CREATE TRIGGER skip_goal_score BEFORE UPDATE OF first_score ON local_rounds
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(self.act("first", "score", **mark, status=503), {"error": "storage_unavailable"})
            self.assertEqual(self.rounds("first"), [started])
            self.assertEqual(self.rounds("second"), [started])
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("DROP TRIGGER skip_goal_score")
            self.now = started["deadline"] - 1
            body = {"action": "score", **mark}
            results = together(
                lambda: request(self.port, "POST", ROUTE, self.tokens["first"], body),
                lambda: request(self.port, "POST", ROUTE, self.tokens["second"], body),
            )
            self.assertCountEqual([status for status, _ in results], [200, 409])
            winner = "first" if results[0][0] == 200 else "second"
            finished = next(response["round"] for status, response in results if status == 200)
            self.assertIs(pending["finish_on_marker"], True)
            self.assertIs(finished["finish_on_marker"], True)
            self.assertEqual((finished["status"], finished["remaining"], finished["marker"]), ("finished", 0, None))
            self.assertEqual(finished["result"], {"winner_id": roles[winner]["id"], "draw": False})
            self.assertEqual(finished["players"], [
                {"character_id": roles[account]["id"], "score": int(account == winner)}
                for account in ("first", "second")
            ])

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.rounds("first"), [finished])
            self.assertEqual(self.rounds("second"), [finished])
            self.assertEqual(self.rounds("outsider"), [])
            self.assertEqual(self.act(winner, "score", **mark, status=409), {"error": "round_finished"})
            self.assertEqual(self.rounds("first"), [finished])

    def test_deadline_precedes_the_first_marker(self):
        """Close a goal round with a draw when its first event is at the deadline."""
        with self.serve():
            self.enter("first")
            second = self.enter("second")
            target = second["id"]
            self.assertEqual(self.act("first", "invite", target=target, finish_on_marker=1, status=400),
                             {"error": "invalid_round_mode"})
            pending = self.act("first", "invite", target=target, finish_on_marker=True, status=201)["round"]
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            self.now = started["deadline"]
            self.assertEqual(self.act("first", "score", round_id=pending["id"], marker=started["marker"], status=409),
                             {"error": "round_finished"})
            finished, = self.rounds("first")
            self.assertEqual((finished["status"], [entry["score"] for entry in finished["players"]]),
                             ("finished", [0, 0]))
            self.assertEqual(finished["result"], {"winner_id": None, "draw": True})
            self.assertEqual(self.rounds("second"), [finished])

    def test_deadline_rolls_back_if_writing_one_due_result_is_skipped(self):
        """Keep both rounds unsettled until all due results can be saved."""
        with self.serve():
            roles = {account: self.enter(account) for account in ACCOUNTS}
            rounds = []
            for _ in range(2):
                pending = self.act("first", "invite", target=roles["second"]["id"], status=201)["round"]
                rounds.append(self.act("second", "accept", round_id=pending["id"])["round"])
            first, second = rounds
            self.act("first", "score", round_id=first["id"], marker=first["marker"])
            self.now = second["deadline"]
            with closing(sqlite3.connect(self.database)) as database:
                database.execute(f"""
                    CREATE TRIGGER skip_deadline_outcome BEFORE UPDATE OF finished ON local_rounds
                    WHEN OLD.id = {second['id']}
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            unavailable = {"error": "storage_unavailable"}
            with self.subTest(operation="read due rounds"):
                self.assertEqual(self.call("GET", ROUTE, self.tokens["first"], status=503), unavailable)
            with self.subTest(operation="respond to a late marker"):
                self.assertEqual(self.act("second", "score", round_id=second["id"],
                                          marker=second["marker"], status=503), unavailable)
            with closing(sqlite3.connect(self.database)) as database:
                stored = database.execute("""
                    SELECT id, first_score, second_score, finished FROM local_rounds ORDER BY id
                """).fetchall()
                self.assertEqual(stored, [(first["id"], 1, 0, 0), (second["id"], 0, 0, 0)])
                database.execute("DROP TRIGGER skip_deadline_outcome")

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.act("second", "score", round_id=second["id"],
                                      marker=second["marker"], status=409), {"error": "round_finished"})
            finished = self.rounds("first")
            self.assertEqual([round_["status"] for round_ in finished], ["finished", "finished"])
            self.assertEqual([round_["result"] for round_ in finished], [
                {"winner_id": roles["first"]["id"], "draw": False}, {"winner_id": None, "draw": True},
            ])
            self.assertEqual(self.rounds("second"), finished)
            self.assertEqual(self.rounds("outsider"), [])
            self.assertEqual(self.rounds("first"), finished)
