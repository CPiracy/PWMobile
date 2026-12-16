import sqlite3
import unittest
from contextlib import closing, contextmanager
from http.client import RemoteDisconnected
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from test_local_accounts import OTHER_KEY, together
from test_local_world import TEST_KEY, request

from pwm.api.local_world import LocalWorldServer
from pwm.game import global_battle_standings, local_round

ACCOUNTS = {"first": TEST_KEY, "second": OTHER_KEY, "outsider": "outsider-key-for-round-tests-only"}
ROUTE = "/world/round"


class LocalRoundTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "round.sqlite3"
        self.now = 10_000

    @contextmanager
    def serve(self, **options):
        """Start the HTTP world with the test clock and optional round profile.

        Args:
            **options: Keyword arguments for the local world server.

        Yields:
            Control after all test accounts have signed in.
        """
        with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS, **options) as server:
            server.clock = lambda: self.now
            self.port = server.server_port
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                self.tokens = {
                    name: self.call("POST", "/session", key, status=201)["token"] for name, key in ACCOUNTS.items()
                }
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

    def test_ball_admission_requires_one_started_unfinished_round_for_this_role(self):
        """Keep pending, ambiguous and finished rounds out of the admission decision."""
        with self.serve(), closing(sqlite3.connect(self.database)) as database:
            first, second, outsider = [self.enter(account)["id"] for account in ACCOUNTS]

            def current(role):
                return local_round.active_ball_round(database, role, self.now)

            regular = self.act("first", "invite", target=second, status=201)["round"]["id"]
            self.act("second", "accept", round_id=regular)
            match = self.act("first", "invite", target=second, mode="ball", preparation_seconds=4, status=201)["round"][
                "id"
            ]
            self.assertIsNone(current(first))
            self.act("second", "accept", round_id=match)
            self.now += 3
            self.assertIsNone(current(second))
            self.now += 1
            self.assertEqual((current(first), current(second), current(outsider)), (match, match, None))
            other = self.act("first", "invite", target=outsider, mode="ball", status=201)["round"]["id"]
            self.act("outsider", "accept", round_id=other)
            self.assertEqual((current(first), current(second), current(outsider)), (None, match, other))
            self.act("outsider", "leave", round_id=other)
            self.assertEqual(current(first), match)
            self.now += 30
            self.assertIsNone(current(first))

    def test_prepared_round_starts_for_both_roles_after_restart(self):
        """Keep the shared countdown and reject scoring until the start."""
        with self.serve():
            roles = {account: self.enter(account) for account in ACCOUNTS}
            pending = self.act("first", "invite", target=roles["second"]["id"], preparation_seconds=4, status=201)[
                "round"
            ]
            round_id = pending["id"]
            self.assertEqual((pending["status"], pending["preparation_seconds"]), ("pending", 4))
            preparing = self.act("second", "accept", round_id=round_id)["round"]
            self.assertEqual(
                (
                    preparing["status"],
                    preparing["starts_at"],
                    preparing["deadline"],
                    preparing["remaining"],
                    preparing["marker"],
                ),
                ("preparing", 10_004, 10_034, 4, None),
            )
            self.assertEqual(self.rounds("first"), [preparing])
            self.assertEqual(self.rounds("outsider"), [])
            self.assertEqual(
                self.act("first", "score", round_id=round_id, marker=f"marker-{round_id}", status=409),
                {"error": "round_not_started"},
            )

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.now = 10_003
            (ready,) = self.rounds("first")
            self.assertEqual((ready["status"], ready["remaining"]), ("preparing", 1))
            self.assertEqual(ready, self.rounds("second")[0])
            self.assertEqual(self.act("second", "leave", round_id=round_id, status=409), {"error": "round_not_started"})
            self.now = 10_004
            (started,) = self.rounds("second")
            self.assertEqual((started["status"], started["remaining"]), ("active", 30))
            self.assertEqual(started, self.rounds("first")[0])
            scored = self.act("second", "score", round_id=round_id, marker=started["marker"])["round"]
            self.assertEqual([player["score"] for player in scored["players"]], [0, 1])
            self.now = 10_034
            self.assertEqual(
                self.act("first", "score", round_id=round_id, marker=started["marker"], status=409),
                {"error": "round_finished"},
            )
            (finished,) = self.rounds("second")
            self.assertEqual(finished, self.rounds("first")[0])
            self.assertEqual(finished["result"], {"winner_id": roles["second"]["id"], "draw": False})

    def test_preparation_does_not_consume_the_last_instant_in_a_season(self):
        """Keep a seasonal invitation pending if no play time would remain."""
        with self.serve(round_seasons=[{"starts_at": 10_000, "ends_at": 10_004}]):
            self.enter("first")
            target = self.enter("second")["id"]
            for seconds in (True, -1, 31, None):
                with self.subTest(seconds=seconds):
                    self.assertEqual(
                        self.act("first", "invite", target=target, preparation_seconds=seconds, status=400),
                        {"error": "invalid_round_mode"},
                    )
            pending = self.act("first", "invite", target=target, seasonal=True, preparation_seconds=4, status=201)[
                "round"
            ]
            self.assertEqual(
                self.act("second", "accept", round_id=pending["id"], status=409), {"error": "round_season_unavailable"}
            )
            self.assertEqual(self.rounds("first"), [pending])
            shorter = self.act("first", "invite", target=target, seasonal=True, preparation_seconds=3, status=201)[
                "round"
            ]
            accepted = self.act("second", "accept", round_id=shorter["id"])["round"]
            self.assertEqual(
                (accepted["status"], accepted["starts_at"], accepted["deadline"]), ("preparing", 10_003, 10_004)
            )
            self.now = 10_003
            self.assertEqual(self.rounds("second")[1]["remaining"], 1)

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
            self.assertEqual(
                self.act("first", "accept", round_id=round_id, status=404), {"error": "round_invitation_not_found"}
            )
            self.assertEqual(
                self.act("outsider", "accept", round_id=round_id, status=404), {"error": "round_not_found"}
            )
            self.now += 5
            started = self.act("second", "accept", round_id=round_id)["round"]
            self.assertEqual((started["status"], started["deadline"], started["remaining"]), ("active", 10_035, 30))
            marker = started["marker"]
            self.assertIsInstance(marker, str)
            self.assertEqual(self.rounds("first"), [started])
            self.assertEqual(
                self.act("first", "score", round_id=round_id, marker=marker, points=10, status=400),
                {"error": "invalid_round_event"},
            )
            self.assertEqual(
                self.act("first", "score", round_id=round_id, marker="other", status=404),
                {"error": "round_marker_not_found"},
            )
            self.assertEqual(self.rounds("first"), [started])
            self.now = started["deadline"] - 1
            self.assertEqual(
                self.act("second", "accept", round_id=round_id, status=404), {"error": "round_invitation_not_found"}
            )
            scored = self.act("first", "score", round_id=round_id, marker=marker)["round"]
            points = [
                {"character_id": roles["first"]["id"], "score": 1},
                {"character_id": roles["second"]["id"], "score": 0},
            ]
            self.assertEqual((scored["players"], scored["remaining"], scored["result"]), (points, 1, None))
            self.assertEqual(
                self.act("first", "score", round_id=round_id, marker=marker, status=409),
                {"error": "round_already_scored"},
            )

        with closing(sqlite3.connect(self.database)) as database:
            database.execute("ALTER TABLE local_rounds DROP COLUMN finish_on_marker")
            database.execute("ALTER TABLE local_rounds DROP COLUMN left_by")
            database.execute("ALTER TABLE local_rounds DROP COLUMN season_id")
        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.now = started["deadline"]
            self.assertEqual(
                self.act("second", "score", round_id=round_id, marker=marker, status=409), {"error": "round_finished"}
            )
            (finished,) = self.rounds("first")
            self.assertEqual((finished["players"], finished["status"], finished["remaining"]), (points, "finished", 0))
            self.assertEqual(finished["result"], {"winner_id": roles["first"]["id"], "draw": False})
            self.assertEqual(self.rounds("second"), [finished])
            self.assertEqual(self.rounds("outsider"), [])
            self.assertEqual(
                self.act("outsider", "score", round_id=round_id, marker=marker, status=404),
                {"error": "round_not_found"},
            )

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
            (final,) = self.rounds("second")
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
            self.assertEqual(
                self.act("first", "score", **(mark | {"marker": "other"}), status=404),
                {"error": "round_marker_not_found"},
            )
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
            self.assertEqual(
                finished["players"],
                [
                    {"character_id": roles[account]["id"], "score": int(account == winner)}
                    for account in ("first", "second")
                ],
            )

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.rounds("first"), [finished])
            self.assertEqual(self.rounds("second"), [finished])
            self.assertEqual(self.rounds("outsider"), [])
            self.assertEqual(self.act(winner, "score", **mark, status=409), {"error": "round_finished"})
            self.assertEqual(self.rounds("first"), [finished])

    def test_ball_turns_keep_one_shared_position_and_commit_the_first_point_once(self):
        """Share the ball across roles and persist one goal without applying stale moves."""
        with self.serve():
            roles = {account: self.enter(account) for account in ACCOUNTS}
            target = roles["second"]["id"]
            pending = self.act("first", "invite", target=target, mode="ball", status=201)["round"]
            self.assertEqual(pending.get("mode"), "ball")
            self.assertEqual(pending["ball"], {"position": 0, "version": 0, "turn_id": None})
            self.assertEqual(self.rounds("second"), [pending])
            self.assertEqual(self.rounds("outsider"), [])
            round_id = pending["id"]
            move = {"round_id": round_id, "direction": 1, "version": 0}
            self.assertEqual(self.act("first", "move_ball", **move, status=409), {"error": "round_not_started"})
            started = self.act("second", "accept", round_id=round_id)["round"]
            self.assertIsNone(started["marker"])
            self.assertEqual(started["ball"], {"position": 0, "version": 0, "turn_id": roles["first"]["id"]})
            self.assertEqual(self.rounds("first"), [started])
            self.assertEqual(self.act("outsider", "move_ball", **move, status=404), {"error": "round_not_found"})
            self.assertEqual(self.act("second", "move_ball", **move, status=409), {"error": "round_ball_not_your_turn"})
            self.assertEqual(
                self.act("first", "move_ball", **(move | {"direction": True}), status=400),
                {"error": "invalid_round_ball_event"},
            )
            self.assertEqual(
                self.act("first", "score", round_id=round_id, marker=f"marker-{round_id}", status=409),
                {"error": "round_marker_unavailable"},
            )
            advanced = self.act("first", "move_ball", **move)["round"]
            self.assertEqual(advanced["ball"], {"position": 1, "version": 1, "turn_id": roles["second"]["id"]})
            self.assertEqual(self.act("first", "move_ball", **move, status=409), {"error": "round_ball_stale"})

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.rounds("first"), [advanced])
            self.assertEqual(self.rounds("second"), [advanced])
            near = self.act("second", "move_ball", **(move | {"version": 1}))["round"]
            self.assertEqual(near["ball"], {"position": 2, "version": 2, "turn_id": roles["first"]["id"]})
            goal = move | {"version": 2}
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_ball_goal BEFORE UPDATE OF first_score ON local_rounds
                    WHEN NEW.first_score = 1 BEGIN SELECT RAISE(IGNORE); END
                """)
                try:
                    self.assertEqual(
                        self.act("first", "move_ball", **goal, status=503), {"error": "storage_unavailable"}
                    )
                    self.assertEqual(self.rounds("first"), [near])
                    self.assertEqual(self.rounds("second"), [near])
                finally:
                    database.execute("DROP TRIGGER skip_ball_goal")
            body = {"action": "move_ball", **goal}
            results = together(
                lambda: request(self.port, "POST", ROUTE, self.tokens["first"], body),
                lambda: request(self.port, "POST", ROUTE, self.tokens["first"], body),
            )
            self.assertCountEqual([status for status, _ in results], [200, 409])
            finished = next(response["round"] for status, response in results if status == 200)
            self.assertEqual(finished["ball"], {"position": 0, "version": 3, "turn_id": None})
            self.assertEqual(finished["result"], {"winner_id": roles["first"]["id"], "draw": False})
            self.assertEqual([player["score"] for player in finished["players"]], [1, 0])
            self.assertEqual(self.rounds("first"), [finished])
            self.assertEqual(self.rounds("second"), [finished])

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.rounds("first"), [finished])
            self.assertEqual(self.rounds("second"), [finished])
            self.assertEqual(self.act("first", "move_ball", **goal, status=409), {"error": "round_finished"})

    def test_ball_protection_expires_without_extending_or_changing_the_score(self):
        """Keep control for five seconds and transfer it without moving or scoring."""
        with self.serve():
            roles = {account: self.enter(account) for account in ACCOUNTS}
            start = self.now
            first, second = (roles[account]["id"] for account in ("first", "second"))
            pending = self.act("first", "invite", target=second, mode="ball", target_score=2, status=201)["round"]
            request = {"round_id": pending["id"], "version": 0}
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            protected = self.act("first", "protect_ball", **request)["round"]
            self.assertEqual(
                protected["ball"], {"position": 0, "version": 0, "turn_id": first, "protected_until": start + 5}
            )
            self.assertEqual(protected["players"], started["players"])
            self.now = start + 1
            self.assertEqual(self.act("first", "protect_ball", **request)["round"]["ball"], protected["ball"])
            self.assertEqual(
                self.act("second", "protect_ball", **request, status=409), {"error": "round_ball_not_your_turn"}
            )
            self.assertEqual(
                self.act("first", "snatch_ball", **request, status=409), {"error": "round_ball_already_controlled"}
            )
            self.assertEqual(self.act("outsider", "snatch_ball", **request, status=404), {"error": "round_not_found"})
            self.assertEqual(
                self.act("second", "snatch_ball", round_id=pending["id"], version=True, status=400),
                {"error": "invalid_round_ball_event"},
            )

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.now = start + 4
            (before,) = self.rounds("second")
            self.assertEqual(before["ball"], protected["ball"])
            self.assertEqual(
                self.act("second", "snatch_ball", **request, status=409), {"error": "round_ball_protected"}
            )
            self.assertEqual(self.rounds("first"), [before])
            self.now = start + 5
            self.assertEqual(self.rounds("second")[0]["ball"], started["ball"])
            replayed = self.act("first", "protect_ball", **request)["round"]
            self.assertEqual(replayed["ball"], started["ball"])
            snatched = self.act("second", "snatch_ball", **request)["round"]
            self.assertEqual(snatched["ball"], {"position": 0, "version": 1, "turn_id": second})
            self.assertEqual(snatched["players"], before["players"])
            self.assertEqual(self.act("second", "snatch_ball", **request, status=409), {"error": "round_ball_stale"})
            self.assertEqual(self.act("second", "protect_ball", **request, status=409), {"error": "round_ball_stale"})
            self.assertEqual(self.rounds("first"), [snatched])

            for version, owner, next_owner in ((1, "second", first), (2, "first", second), (3, "second", first)):
                turn = request | {"version": version}
                self.act(owner, "protect_ball", **turn)
                moved = self.act(owner, "move_ball", direction=1, **turn)["round"]
                self.assertEqual(
                    moved["ball"], {"position": version % 3, "version": version + 1, "turn_id": next_owner}
                )
            self.assertEqual([player["score"] for player in moved["players"]], [1, 0])

            final_turn = request | {"version": 4}
            self.now = started["deadline"] - 1
            self.act("first", "protect_ball", **final_turn)
            self.now = started["deadline"]
            self.assertEqual(self.act("second", "snatch_ball", **final_turn, status=409), {"error": "round_finished"})
            self.assertEqual(self.act("first", "protect_ball", **final_turn, status=409), {"error": "round_finished"})
            (finished,) = self.rounds("first")
            self.assertEqual(finished["ball"], {"position": 0, "version": 4, "turn_id": None})
            self.assertEqual(finished["players"], moved["players"])

            marker = self.act("first", "invite", target=second, status=201)["round"]
            self.act("second", "accept", round_id=marker["id"])
            for account, action in (("first", "protect_ball"), ("second", "snatch_ball")):
                self.assertEqual(
                    self.act(account, action, round_id=marker["id"], version=0, status=409),
                    {"error": "round_ball_unavailable"},
                )
            self.assertNotIn("ball", self.rounds("first")[-1])

    def test_ball_target_score_persists_goal_reset_and_finishes_on_the_second_goal(self):
        """Keep the next turn and accumulated score in one durable ball move."""
        with self.serve():
            roles = {player: self.enter(player) for player in ("first", "second")}
            target = roles["second"]["id"]
            for mode, value in ((None, 2), ("ball", 1), ("ball", 4), ("ball", True), ("ball", None)):
                self.assertEqual(
                    self.act("first", "invite", target=target, mode=mode, target_score=value, status=400),
                    {"error": "invalid_round_mode"},
                )
            pending = self.act("first", "invite", target=target, mode="ball", target_score=2, status=201)["round"]
            self.assertEqual(pending["target_score"], 2)
            round_id = pending["id"]
            self.act("second", "accept", round_id=round_id)
            self.act("first", "move_ball", round_id=round_id, direction=1, version=0)
            near = self.act("second", "move_ball", round_id=round_id, direction=1, version=1)["round"]
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_ball_reset BEFORE UPDATE OF ball_version ON local_rounds
                    WHEN NEW.ball_version = 3 BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.act("first", "move_ball", round_id=round_id, direction=1, version=2, status=503),
                {"error": "storage_unavailable"},
            )
            self.assertEqual(self.rounds("second"), [near])
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute("DROP TRIGGER skip_ball_reset")
            first = self.act("first", "move_ball", round_id=round_id, direction=1, version=2)["round"]
            self.assertEqual(first["status"], "active")
            self.assertEqual(first["ball"], {"position": 0, "version": 3, "turn_id": target})
            self.assertEqual([player["score"] for player in first["players"]], [1, 0])

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.rounds("first"), [first])
            self.assertEqual(
                self.act("first", "move_ball", round_id=round_id, direction=1, version=2, status=409),
                {"error": "round_ball_stale"},
            )
            for version, account in enumerate(("second", "first", "second"), 3):
                finished = self.act(account, "move_ball", round_id=round_id, direction=1, version=version)["round"]
            self.assertEqual(finished["ball"], {"position": 0, "version": 6, "turn_id": None})
            self.assertEqual([player["score"] for player in finished["players"]], [2, 0])
            self.assertEqual(finished["result"], {"winner_id": roles["first"]["id"], "draw": False})

            other = self.act("first", "invite", target=target, mode="ball", target_score=3, status=201)["round"]
            started = self.act("second", "accept", round_id=other["id"])["round"]
            for version, account in enumerate(("first", "second", "first")):
                self.act(account, "move_ball", round_id=other["id"], direction=-1, version=version)
            self.now = started["deadline"]
            self.assertEqual(
                self.act("second", "move_ball", round_id=other["id"], direction=-1, version=3, status=409),
                {"error": "round_finished"},
            )
            timed_out = self.rounds("second")[-1]
            self.assertEqual(timed_out["result"], {"winner_id": target, "draw": False})

        with self.serve():
            for player, role in roles.items():
                self.enter(player, role)
                self.assertEqual(self.rounds(player), [finished, timed_out])

    def test_profiled_team_match_publishes_one_goal_to_both_roles_and_resets_ball(self):
        """Publish the same profiled team score and reset after one goal."""
        profile = {"location": "training-field", "teams": ["red", "blue"]}
        with self.serve():
            roles = {player: self.enter(player) for player in ("first", "second")}
            target = roles["second"]["id"]
            for mode, invalid in ((None, profile), ("ball", {"location": "field", "teams": ["red", "red"]})):
                self.assertEqual(
                    self.act("first", "invite", target=target, mode=mode, match_profile=invalid, status=400),
                    {"error": "invalid_round_mode"},
                )
            self.assertEqual(self.rounds("first"), [])
            invited = self.act(
                "first", "invite", target=target, mode="ball", match_profile=profile, target_score=2, status=201
            )["round"]
            started = self.act("second", "accept", round_id=invited["id"])["round"]
            self.assertEqual(started["match"]["teams"], [{"name": "red", "score": 0}, {"name": "blue", "score": 0}])
            for version, player in enumerate(("first", "second", "first")):
                result = self.act(player, "move_ball", round_id=invited["id"], direction=1, version=version)["round"]
            self.assertEqual(
                result["match"],
                {
                    "location": "training-field",
                    "teams": [{"name": "red", "score": 1}, {"name": "blue", "score": 0}],
                },
            )
            self.assertEqual(result["ball"]["position"], 0)
            self.assertEqual(self.rounds("first"), self.rounds("second"))

        with self.serve():
            for player, role in roles.items():
                self.enter(player, role)
            self.assertEqual(self.rounds("first"), [result])
            self.assertEqual(self.rounds("second"), [result])
            self.assertEqual(
                self.act("first", "move_ball", round_id=invited["id"], direction=1, version=2, status=409),
                {"error": "round_ball_stale"},
            )

    def test_ball_respects_deadline_and_preserves_a_legacy_marker_invitation(self):
        """Migrate marker rounds and reject overdue play in the new ball schema."""
        with self.serve():
            roles = {account: self.enter(account) for account in ("first", "second")}
            target = roles["second"]["id"]
            marker = self.act("first", "invite", target=target, status=201)["round"]
        with closing(sqlite3.connect(self.database)) as database, database:
            columns = {row[1] for row in database.execute("PRAGMA table_info(local_rounds)")}
            for column in ("ball_version", "ball_position", "ball_goals", "ball_protected_until"):
                if column in columns:
                    database.execute(f"ALTER TABLE local_rounds DROP COLUMN {column}")

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.rounds("second"), [marker])
            self.assertEqual(
                self.act("first", "invite", target=target, mode="ball", finish_on_marker=True, status=400),
                {"error": "invalid_round_mode"},
            )
            ball = self.act("first", "invite", target=target, mode="ball", status=201)["round"]
            self.act("second", "accept", round_id=ball["id"])
            for version, account in enumerate(("first", "second", "first")):
                played = self.act(account, "move_ball", round_id=ball["id"], direction=-1, version=version)["round"]
            self.assertEqual([player["score"] for player in played["players"]], [0, 1])
            self.assertEqual(played["result"], {"winner_id": target, "draw": False})
            self.assertEqual(played["ball"], {"position": 0, "version": 3, "turn_id": None})

            ball = self.act("first", "invite", target=target, mode="ball", status=201)["round"]
            started = self.act("second", "accept", round_id=ball["id"])["round"]
            self.now = started["deadline"]
            moved = self.act("first", "move_ball", round_id=ball["id"], direction=-1, version=0, status=409)
            self.assertEqual(moved, {"error": "round_finished"})
            finished = self.rounds("second")[-1]
            self.assertEqual(finished["result"], {"winner_id": None, "draw": True})
            self.assertEqual(finished["ball"], {"position": 0, "version": 0, "turn_id": None})

    def test_deadline_precedes_the_first_marker(self):
        """Close a goal round with a draw when its first event is at the deadline."""
        with self.serve():
            self.enter("first")
            second = self.enter("second")
            target = second["id"]
            self.assertEqual(
                self.act("first", "invite", target=target, finish_on_marker=1, status=400),
                {"error": "invalid_round_mode"},
            )
            pending = self.act("first", "invite", target=target, finish_on_marker=True, status=201)["round"]
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            self.now = started["deadline"]
            self.assertEqual(
                self.act("first", "score", round_id=pending["id"], marker=started["marker"], status=409),
                {"error": "round_finished"},
            )
            (finished,) = self.rounds("first")
            self.assertEqual(
                (finished["status"], [entry["score"] for entry in finished["players"]]), ("finished", [0, 0])
            )
            self.assertEqual(finished["result"], {"winner_id": None, "draw": True})
            self.assertEqual(self.rounds("second"), [finished])

    def test_leaving_an_active_round_preserves_one_private_result_after_restart(self):
        """Save the other participant as winner while preserving earned points."""
        with self.serve():
            roles = {account: self.enter(account) for account in ACCOUNTS}
            target = roles["second"]["id"]
            pending = self.act("first", "invite", target=target, status=201)["round"]
            round_id = pending["id"]
            self.assertEqual(self.act("first", "leave", round_id=round_id, status=409), {"error": "round_not_started"})
            started = self.act("second", "accept", round_id=round_id)["round"]
            self.assertEqual(self.act("outsider", "leave", round_id=round_id, status=404), {"error": "round_not_found"})
            self.assertEqual(
                self.act("first", "leave", round_id=round_id, left_by=target, status=400),
                {"error": "invalid_round_event"},
            )
            scored = self.act("first", "score", round_id=round_id, marker=started["marker"])["round"]
            self.now = started["deadline"] - 1
            finished = self.act("first", "leave", round_id=round_id)["round"]
            self.assertEqual((finished["status"], finished["remaining"], finished["marker"]), ("finished", 0, None))
            self.assertEqual(finished["deadline"], started["deadline"])
            self.assertEqual(finished["players"], scored["players"])
            self.assertEqual(
                finished["result"],
                {
                    "winner_id": target,
                    "draw": False,
                    "left_by": roles["first"]["id"],
                },
            )

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.now = started["deadline"] + 1
            for account in ("first", "second"):
                with self.subTest(account=account):
                    self.assertEqual(
                        self.act(account, "leave", round_id=round_id, status=409), {"error": "round_finished"}
                    )
                    self.assertEqual(self.rounds(account), [finished])
            self.assertEqual(self.rounds("outsider"), [])

    def test_deadline_precedes_leaving_in_either_mode(self):
        """Keep the deadline result when leave arrives at or after the cutoff.

        Rewind the server clock before reading to confirm the action saved the result.
        """
        with self.serve():
            first = self.enter("first")
            second = self.enter("second")
            for finish_on_marker, elapsed in ((False, 0), (False, 1), (True, 0), (True, 1)):
                with self.subTest(finish_on_marker=finish_on_marker, elapsed=elapsed):
                    pending = self.act(
                        "first", "invite", target=second["id"], finish_on_marker=finish_on_marker, status=201
                    )["round"]
                    round_id = pending["id"]
                    started = self.act("second", "accept", round_id=round_id)["round"]
                    if not finish_on_marker:
                        self.act("first", "score", round_id=round_id, marker=started["marker"])
                    self.now = started["deadline"] + elapsed
                    self.assertEqual(
                        self.act("first", "leave", round_id=round_id, status=409), {"error": "round_finished"}
                    )
                    self.now = started["deadline"] - 1
                    finished = self.rounds("second")[-1]
                    self.assertEqual(finished["status"], "finished")
                    expected = (
                        {"winner_id": None, "draw": True}
                        if finish_on_marker
                        else {
                            "winner_id": first["id"],
                            "draw": False,
                        }
                    )
                    self.assertEqual(finished["result"], expected)

    def test_concurrent_leaves_settle_one_result(self):
        """Allow one participant's leave to win the storage race."""
        with self.serve():
            roles = {account: self.enter(account) for account in ("first", "second")}
            pending = self.act("first", "invite", target=roles["second"]["id"], finish_on_marker=True, status=201)[
                "round"
            ]
            round_id = pending["id"]
            self.act("second", "accept", round_id=round_id)
            body = {"action": "leave", "round_id": round_id}
            results = together(
                lambda: request(self.port, "POST", ROUTE, self.tokens["first"], body),
                lambda: request(self.port, "POST", ROUTE, self.tokens["second"], body),
            )
            self.assertCountEqual([status for status, _ in results], [200, 409])
            left, winner = ("first", "second") if results[0][0] == 200 else ("second", "first")
            finished = next(response["round"] for status, response in results if status == 200)
            self.assertEqual(
                finished["result"],
                {
                    "winner_id": roles[winner]["id"],
                    "draw": False,
                    "left_by": roles[left]["id"],
                },
            )
            self.assertEqual(self.rounds("first"), [finished])
            self.assertEqual(self.rounds("second"), [finished])

    def test_leaving_can_be_retried_after_a_storage_failure(self):
        """Keep the round active when saving the exit is skipped."""
        with self.serve():
            first = self.enter("first")
            second = self.enter("second")
            pending = self.act("first", "invite", target=second["id"], status=201)["round"]
            round_id = pending["id"]
            started = self.act("second", "accept", round_id=round_id)["round"]
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("""
                    CREATE TRIGGER skip_leave BEFORE UPDATE OF finished ON local_rounds
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(
                self.act("second", "leave", round_id=round_id, status=503), {"error": "storage_unavailable"}
            )
            self.assertEqual(self.rounds("first"), [started])
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("DROP TRIGGER skip_leave")
            finished = self.act("second", "leave", round_id=round_id)["round"]
            self.assertEqual(
                finished["result"],
                {
                    "winner_id": first["id"],
                    "draw": False,
                    "left_by": second["id"],
                },
            )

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
                    WHEN OLD.id = {second["id"]}
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            unavailable = {"error": "storage_unavailable"}
            with self.subTest(operation="read due rounds"):
                self.assertEqual(self.call("GET", ROUTE, self.tokens["first"], status=503), unavailable)
            with self.subTest(operation="respond to a late marker"):
                self.assertEqual(
                    self.act("second", "score", round_id=second["id"], marker=second["marker"], status=503), unavailable
                )
            with closing(sqlite3.connect(self.database)) as database:
                stored = database.execute("""
                    SELECT id, first_score, second_score, finished FROM local_rounds ORDER BY id
                """).fetchall()
                self.assertEqual(stored, [(first["id"], 1, 0, 0), (second["id"], 0, 0, 0)])
                database.execute("DROP TRIGGER skip_deadline_outcome")

        with self.serve():
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(
                self.act("second", "score", round_id=second["id"], marker=second["marker"], status=409),
                {"error": "round_finished"},
            )
            finished = self.rounds("first")
            self.assertEqual([round_["status"] for round_ in finished], ["finished", "finished"])
            self.assertEqual(
                [round_["result"] for round_ in finished],
                [
                    {"winner_id": roles["first"]["id"], "draw": False},
                    {"winner_id": None, "draw": True},
                ],
            )
            self.assertEqual(self.rounds("second"), finished)
            self.assertEqual(self.rounds("outsider"), [])
            self.assertEqual(self.rounds("first"), finished)

    def test_seasonal_ball_goal_contributes_to_only_its_original_window(self):
        """Preserve a scored ball round through the seasonal boundary."""
        windows = [{"starts_at": 10_000, "ends_at": 10_004}, {"starts_at": 10_004, "ends_at": 10_100}]
        with self.serve(round_seasons=windows):
            roles = {account: self.enter(account) for account in ("first", "second")}
            pending = self.act("first", "invite", target=roles["second"]["id"], mode="ball", seasonal=True, status=201)[
                "round"
            ]
            playing = self.act("second", "accept", round_id=pending["id"])["round"]
            self.assertEqual((playing["season_id"], playing["deadline"]), ("10000:10004", 10_004))
            self.now = 10_003
            for version, account in enumerate(("first", "second", "first")):
                finished = self.act(account, "move_ball", round_id=pending["id"], direction=1, version=version)["round"]
            self.assertEqual(finished["result"], {"winner_id": roles["first"]["id"], "draw": False})

        self.now = 10_004
        with self.serve(round_seasons=windows):
            for account, role in roles.items():
                self.enter(account, role)
                state = self.call("GET", ROUTE, self.tokens[account])
                self.assertEqual(state["rounds"], [finished])
                self.assertEqual(state["season"]["current"]["wins"], 0)
                previous = state["season"]["last_finished"]
                expected_results = (int(account == "first"), int(account == "second"))
                self.assertEqual((previous["wins"], previous["losses"]), expected_results)

    def test_season_rollover_counts_the_last_old_and_first_new_round_once(self):
        """Show complementary private tallies across rollover and repeated reconnects."""
        windows = [{"starts_at": 9_900, "ends_at": 10_005}, {"starts_at": 10_005, "ends_at": 10_100}]
        old = {"id": "9900:10005", **windows[0]}
        new = {"id": "10005:10100", **windows[1]}
        empty = {"wins": 0, "losses": 0, "draws": 0}
        win = empty | {"wins": 1}
        loss = empty | {"losses": 1}
        with self.serve(round_seasons=windows):
            roles = {account: self.enter(account) for account in ACCOUNTS}
            pending = self.act("first", "invite", target=roles["second"]["id"], seasonal=True, status=201)["round"]
            self.assertEqual(pending["season_id"], old["id"])
            self.assertEqual(self.rounds("second"), [pending])
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            self.assertEqual(started["deadline"], 10_005)
            old_mark = {"round_id": started["id"], "marker": started["marker"]}
            self.now = 10_004
            self.act("first", "score", **old_mark)
            for account in ("first", "second"):
                self.assertEqual(
                    self.call("GET", ROUTE, self.tokens[account])["season"],
                    {"current": old | empty, "last_finished": None},
                )

        self.now = 10_005
        with self.serve(round_seasons=windows):
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.act("second", "score", **old_mark, status=409), {"error": "round_finished"})
            first, second = [self.call("GET", ROUTE, self.tokens[name]) for name in ("first", "second")]
            self.assertEqual(first["rounds"], second["rounds"])
            self.assertEqual(first["rounds"][0]["result"], {"winner_id": roles["first"]["id"], "draw": False})
            self.assertEqual(first["season"], {"current": new | empty, "last_finished": old | win})
            self.assertEqual(second["season"], {"current": new | empty, "last_finished": old | loss})
            pending = self.act(
                "first", "invite", target=roles["second"]["id"], seasonal=True, finish_on_marker=True, status=201
            )["round"]
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            self.assertEqual((started["season_id"], started["deadline"]), (new["id"], 10_035))
            new_mark = {"round_id": started["id"], "marker": started["marker"]}
            self.act("second", "score", **new_mark)

        with self.serve(round_seasons=windows):
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.act("second", "score", **new_mark, status=409), {"error": "round_finished"})
            self.assertEqual(self.rounds("first"), self.rounds("second"))
            for account, current, previous in (("first", loss, win), ("second", win, loss), ("outsider", empty, empty)):
                expected = {"current": new | current, "last_finished": old | previous}
                for _ in range(2):
                    self.assertEqual(self.call("GET", ROUTE, self.tokens[account])["season"], expected)
            self.assertEqual(self.rounds("outsider"), [])
            reserve = self.call("POST", "/characters", self.tokens["first"], {"name": "First reserve"}, status=201)
            self.enter("first", reserve)
            self.assertEqual(
                self.act("first", "invite", target=roles["first"]["id"], seasonal=True, status=404),
                {"error": "character_not_found"},
            )
            reserve_view = self.call("GET", ROUTE, self.tokens["first"])
            self.assertEqual(
                reserve_view, {"rounds": [], "season": {"current": new | empty, "last_finished": old | empty}}
            )

    def test_seasonal_invitation_requires_an_active_window_at_invite_and_accept(self):
        """Restrict the opt-in invitation while keeping ordinary rounds available."""
        with self.serve():
            first = self.enter("first")
            second = self.enter("second")
            target = second["id"]
            self.assertEqual(
                self.act("first", "invite", target=target, seasonal=True, status=409),
                {"error": "round_season_unavailable"},
            )
            self.assertEqual(self.call("GET", ROUTE, self.tokens["first"]), {"rounds": []})

        windows = [{"starts_at": 10_001, "ends_at": 10_005}, {"starts_at": 10_005, "ends_at": 10_100}]
        with self.serve(round_seasons=windows):
            self.enter("first", first)
            self.enter("second", second)
            self.assertEqual(
                self.act("first", "invite", target=target, seasonal=True, status=409),
                {"error": "round_season_unavailable"},
            )
            self.now = 10_001
            old = self.act("first", "invite", target=target, seasonal=True, status=201)["round"]
            self.now = 10_005
            self.assertEqual(
                self.act("second", "accept", round_id=old["id"], status=409), {"error": "round_season_unavailable"}
            )
            ordinary = self.act("first", "invite", target=target, finish_on_marker=True, status=201)["round"]
            started = self.act("second", "accept", round_id=ordinary["id"])["round"]
            self.assertNotIn("season_id", started)
            self.act("first", "score", round_id=started["id"], marker=started["marker"])
            tally = self.call("GET", ROUTE, self.tokens["first"])["season"]
            self.assertEqual((tally["current"]["wins"], tally["last_finished"]["wins"]), (0, 0))

    def test_army_standings_use_the_selected_calendar_without_changing_role_rankings(self):
        windows = [{"starts_at": 9_900, "ends_at": 10_005}, {"starts_at": 10_005, "ends_at": 10_100}]
        route = f"{ROUTE}/leaderboard"
        with self.serve(round_seasons=windows):
            first = self.enter("first")
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute(global_battle_standings.SCHEMA)
                database.executemany(
                    "INSERT INTO global_battle_standings VALUES (?, 1, ?, 1, 2, ?)",
                    ((147, 10000, 1), (147, 10005, 2), (800, 10005, 1)),
                )
                database.execute(global_battle_standings.GUILD_SCHEMA)
                database.executemany(
                    "INSERT INTO global_battle_guilds VALUES (147, 1, ?, ?, ?)", ((10000, 10, 20), (10005, 30, 40))
                )
            old = self.call("GET", route, self.tokens["first"])["current"]
            self.assertEqual(list(old["armies"]), ["147"])
            self.assertEqual(old["guilds"]["147"][0]["guild_id"], 10)
            self.assertEqual(old["armies"]["147"][0]["army_id"], 1)
            self.assertEqual(old["leaders"], [])
        self.now = 10_005
        with self.serve(round_seasons=windows):
            self.enter("first", first)
            self.enter("second")
            for account in ("first", "second"):
                result = self.call("GET", route, self.tokens[account])
                self.assertEqual(result["last_finished"], old)
                current = result["current"]
                self.assertEqual(current["leaders"], [])
                self.assertEqual(current["armies"]["147"][0]["army_id"], 2)
                self.assertEqual(current["armies"]["800"][0]["army_id"], 1)
                self.assertEqual(list(current["guilds"]), ["147"])
                self.assertEqual(current["guilds"]["147"][0]["guild_id"], 40)
            self.now = 10_100
            self.assertIsNone(self.call("GET", route, self.tokens["first"])["current"])

    def test_competition_boards_keep_weekly_guild_history_and_supreme_seasons_separate(self):
        windows = [{"starts_at": 10_000, "ends_at": 614_803}, {"starts_at": 614_803, "ends_at": 1_300_000}]
        route = f"{ROUTE}/leaderboard"
        with self.serve(round_seasons=windows):
            first = self.enter("first")
            empty = self.call("GET", route, self.tokens["first"])["current"]
            self.assertNotIn("guild_league", empty)
            self.assertNotIn("supreme_league", empty)
            matches = (
                (147, 614_799, 1, 10, 20),
                (147, 614_800, None, 10, 20),
                (147, 614_802, 1, 10, 20),
                (147, 614_803, 2, 10, 20),
                (147, 614_804, 1, 50, 60),
                (516, 614_801, 2, 30, 40),
                (3542, 614_802, 1, 40, 30),
                (3542, 614_803, 1, 30, 40),
                (800, 614_801, 1, 70, 80),
                (3512, 614_801, 1, 90, 100),
            )
            with closing(sqlite3.connect(self.database)) as database, database:
                database.execute(global_battle_standings.SCHEMA)
                database.execute(global_battle_standings.GUILD_SCHEMA)
                database.executemany(
                    "INSERT INTO global_battle_standings VALUES (?, 1, ?, 1, 2, ?)",
                    ((mode, start, winner) for mode, start, winner, _, _ in matches),
                )
                database.executemany(
                    "INSERT INTO global_battle_guilds VALUES (?, 1, ?, ?, ?)",
                    ((mode, start, first_guild, second_guild) for mode, start, _, first_guild, second_guild in matches),
                )
            self.now = 614_802
            old = self.call("GET", route, self.tokens["first"])["current"]
            guild = old["guild_league"]
            self.assertEqual([(r["guild_id"], r["wins"]) for r in guild["ranking"]], [(10, 2), (20, 0)])
            self.assertEqual(old["supreme_league"]["season_ranking"][0]["guild_id"], 40)
            self.assertEqual(old["supreme_league"]["season_ranking"][0]["wins"], 2)
            self.assertEqual(
                [
                    (week["starts_at"], week["ends_at"], [(r["start_at"], r["winner_guild"]) for r in week["matches"]])
                    for week in guild["weekly_history"]
                ],
                [(614_800, 614_803, [(614_802, 10), (614_800, None)]), (10_000, 614_800, [(614_799, 10)])],
            )
        self.now = 614_803
        with self.serve(round_seasons=windows):
            self.enter("first", first)
            self.enter("second")
            for account in ("first", "second"):
                result = self.call("GET", route, self.tokens[account])
                self.assertEqual(result["last_finished"], old)
                current = result["current"]
                guild = current["guild_league"]
                self.assertEqual([r["guild_id"] for r in guild["ranking"]], [20, 10])
                self.assertEqual(guild["weekly_history"][0]["starts_at"], 614_803)
                self.assertEqual(current["supreme_league"]["season_ranking"][0]["guild_id"], 30)

    def test_leaderboard_changes_seasons_without_mixing_their_finished_rounds(self):
        """Publish the same current and completed standings across independent sessions."""
        windows = [{"starts_at": 9_900, "ends_at": 10_005}, {"starts_at": 10_005, "ends_at": 10_100}]
        previous, current = [window | {"id": f"{window['starts_at']}:{window['ends_at']}"} for window in windows]
        route = f"{ROUTE}/leaderboard"
        with self.serve():
            first = self.enter("first")
            self.call("GET", route, self.tokens["first"], status=404)
        with self.serve(round_seasons=windows):
            roles = {
                "first": self.enter("first", first),
                "second": self.enter("second"),
                "outsider": self.enter("outsider"),
            }
            start = self.act("first", "invite", target=roles["second"]["id"], seasonal=True, status=201)["round"]
            active = self.act("second", "accept", round_id=start["id"])["round"]
            self.act("first", "score", round_id=active["id"], marker=active["marker"])
            self.assertEqual(
                self.call("GET", route, self.tokens["outsider"]),
                {"current": previous | {"leaders": []}, "last_finished": None},
            )

        def result(winner, loser):
            """Encode the deterministic standings for one completed private match.

            Args:
                winner: Name of the test account whose role won.
                loser: Name of the test account whose role lost.

            Returns:
                Expected standing rows for both participating roles.
            """
            return [
                {"character_id": roles[winner]["id"], "rank": 1, "wins": 1, "losses": 0, "draws": 0},
                {"character_id": roles[loser]["id"], "rank": 2, "wins": 0, "losses": 1, "draws": 0},
            ]

        self.now = 10_005
        old_board = previous | {"leaders": result("first", "second")}
        with self.serve(round_seasons=windows):
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(
                self.call("GET", route, self.tokens["outsider"]),
                {"current": current | {"leaders": []}, "last_finished": old_board},
            )
            for account, seasonal in (("second", True), ("outsider", False)):
                new = self.act(
                    "first", "invite", target=roles[account]["id"], seasonal=seasonal, finish_on_marker=True, status=201
                )["round"]
                match = self.act(account, "accept", round_id=new["id"])["round"]
                self.act(account, "score", round_id=match["id"], marker=match["marker"])

        with self.serve(round_seasons=windows):
            expected = {"current": current | {"leaders": result("second", "first")}, "last_finished": old_board}
            for account, role in roles.items():
                self.enter(account, role)
                self.assertEqual(self.call("GET", route, self.tokens[account]), expected)

    def test_due_seasonal_round_is_counted_by_the_first_read_after_the_deadline(self):
        """Record a deadline draw once when either participant reconnects to read."""
        windows = [{"starts_at": 10_000, "ends_at": 10_030}]
        with self.serve(round_seasons=windows):
            self.enter("first")
            second = self.enter("second")
            pending = self.act("first", "invite", target=second["id"], seasonal=True, status=201)["round"]
            self.act("second", "accept", round_id=pending["id"])
            self.now = 10_030
            for account in ("second", "first", "second"):
                view = self.call("GET", ROUTE, self.tokens[account])
                self.assertEqual(view["rounds"][0]["result"], {"winner_id": None, "draw": True})
                self.assertEqual(
                    view["season"],
                    {
                        "current": None,
                        "last_finished": {"id": "10000:10030", **windows[0], "wins": 0, "losses": 0, "draws": 1},
                    },
                )

    def test_rejects_malformed_and_overlapping_season_windows(self):
        """Reject windows whose UTC bounds cannot identify one unambiguous season."""
        for windows in (
            [],
            {},
            [{"starts_at": 1, "ends_at": 1}],
            [{"starts_at": True, "ends_at": 10}],
            [{"starts_at": 1, "ends_at": 2**63}],
            [{"starts_at": 3, "ends_at": 5}, {"starts_at": 1, "ends_at": 4}],
        ):
            with self.subTest(windows=windows), self.assertRaises(ValueError):
                with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS, round_seasons=windows):
                    pass

    def test_only_the_completed_season_winner_can_claim_one_reward(self):
        """Keep the last old and first new results distinct through claims and restart."""
        windows = [{"starts_at": 9_900, "ends_at": 10_005, "reward": "tonic"}, {"starts_at": 10_005, "ends_at": 10_100}]
        old_id = "9900:10005"
        new_id = "10005:10100"
        body = {"action": "claim_season_reward", "season_id": old_id}
        with self.serve(round_seasons=windows):
            roles = {account: self.enter(account) for account in ACCOUNTS}
            pending = self.act(
                "first", "invite", target=roles["second"]["id"], seasonal=True, finish_on_marker=True, status=201
            )["round"]
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            self.now = 10_004
            old = self.act("first", "score", round_id=started["id"], marker=started["marker"])["round"]
            self.assertEqual((old["season_id"], old["result"]["winner_id"]), (old_id, roles["first"]["id"]))
            self.assertEqual(
                self.call("POST", ROUTE, self.tokens["first"], body, status=409), {"error": "round_season_not_finished"}
            )
            self.assertEqual(self.call("GET", "/world/state", self.tokens["first"])["campaign"]["items"], {"tonic": 1})
            self.now = 10_005
            pending = self.act(
                "first", "invite", target=roles["second"]["id"], seasonal=True, finish_on_marker=True, status=201
            )["round"]
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            new = self.act("second", "score", round_id=started["id"], marker=started["marker"])["round"]
            self.assertEqual((new["season_id"], new["result"]["winner_id"]), (new_id, roles["second"]["id"]))
            for account in ("second", "outsider"):
                with self.subTest(account=account):
                    self.assertEqual(
                        self.call("POST", ROUTE, self.tokens[account], body, status=409),
                        {"error": "round_season_reward_ineligible"},
                    )
                    state = self.call("GET", "/world/state", self.tokens[account])
                    self.assertEqual(state["campaign"]["items"], {"tonic": 1})
            self.assertEqual(
                self.act("second", "claim_season_reward", season_id=new_id, status=404),
                {"error": "round_season_reward_not_found"},
            )
            port, token = self.port, self.tokens["first"]
            with self.serve(round_seasons=windows):
                self.enter("first", roles["first"])
                results = together(
                    lambda: request(port, "POST", ROUTE, token, body),
                    lambda: request(self.port, "POST", ROUTE, self.tokens["first"], body),
                )
                receipt = {
                    "reward": {
                        "season_id": old_id,
                        "character_id": roles["first"]["id"],
                        "item": "tonic",
                        "quantity": 1,
                    }
                }
                self.assertCountEqual(results, [(201, receipt), (200, receipt)])
                self.assertEqual(
                    self.call("GET", "/world/state", self.tokens["first"])["campaign"]["items"], {"tonic": 2}
                )

        with closing(sqlite3.connect(self.database)) as database:
            self.assertEqual(
                database.execute("SELECT season_id, character_id FROM local_round_season_receipts").fetchall(),
                [(old_id, roles["first"]["id"])],
            )
        with self.serve(round_seasons=windows):
            for account, role in roles.items():
                self.enter(account, role)
            self.assertEqual(self.call("POST", ROUTE, self.tokens["first"], body), receipt)
            self.assertEqual(self.call("GET", "/world/state", self.tokens["first"])["campaign"]["items"], {"tonic": 2})
            for account, old_wins, new_wins in (("first", 1, 0), ("second", 0, 1)):
                state = self.call("GET", ROUTE, self.tokens[account])
                self.assertEqual(state["rounds"], [old, new])
                self.assertEqual(state["season"]["last_finished"]["wins"], old_wins)
                self.assertEqual(state["season"]["current"]["wins"], new_wins)
            self.assertEqual(self.rounds("outsider"), [])

    def test_leaderboard_and_first_claim_agree_at_the_season_boundary(self):
        """Settle the previous match once when a spectator and winner arrive together."""
        windows = [
            {"starts_at": 10_000, "ends_at": 10_005, "reward": "tonic"},
            {"starts_at": 10_005, "ends_at": 10_030},
        ]
        with self.serve(round_seasons=windows):
            first, second = self.enter("first"), self.enter("second")
            self.enter("outsider")
            invite = self.act("first", "invite", target=second["id"], seasonal=True, status=201)["round"]
            match = self.act("second", "accept", round_id=invite["id"])["round"]
            self.act("first", "score", round_id=match["id"], marker=match["marker"])

            self.now = 10_005
            claim = {"season_id": match["season_id"]}
            board, receipt = together(
                lambda: self.call("GET", f"{ROUTE}/leaderboard", self.tokens["outsider"]),
                lambda: self.act("first", "claim_season_reward", status=201, **claim),
            )
            self.assertEqual(board["current"]["leaders"], [])
            self.assertEqual(
                board["last_finished"]["leaders"],
                [
                    {"character_id": first["id"], "rank": 1, "wins": 1, "losses": 0, "draws": 0},
                    {"character_id": second["id"], "rank": 2, "wins": 0, "losses": 1, "draws": 0},
                ],
            )
            self.assertEqual(self.act("first", "claim_season_reward", **claim), receipt)
            self.assertEqual(self.call("GET", f"{ROUTE}/leaderboard", self.tokens["second"]), board)
            self.assertEqual(self.call("GET", "/world/state", self.tokens["first"])["campaign"]["items"], {"tonic": 2})

    def test_team_match_reward_survives_a_lost_reply_at_the_deadline(self):
        """Recover the same team result, ranking, and reward after the reply is lost."""
        windows = [
            {"starts_at": 10_000, "ends_at": 10_005, "reward": "tonic"},
            {"starts_at": 10_005, "ends_at": 10_030},
        ]
        profile = {"location": "training-field", "teams": ["red", "blue"]}
        claim = {"season_id": "10000:10005"}
        with self.serve(round_seasons=windows):
            first, second = self.enter("first"), self.enter("second")
            pending = self.act(
                "first",
                "invite",
                target=second["id"],
                seasonal=True,
                mode="ball",
                target_score=2,
                match_profile=profile,
                status=201,
            )["round"]
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            self.now = started["deadline"] - 1
            for version, player in enumerate(("first", "second", "first")):
                scored = self.act(player, "move_ball", round_id=pending["id"], direction=1, version=version)["round"]
            self.assertEqual(scored["status"], "active")
            self.assertEqual(scored["match"]["teams"], [{"name": "red", "score": 1}, {"name": "blue", "score": 0}])
            self.now = started["deadline"]
            receipt = {"reward": {**claim, "character_id": first["id"], "item": "tonic", "quantity": 1}}
            with patch("pwm.api.local_world.WorldHandler.reply") as dropped:
                with self.assertRaises(RemoteDisconnected):
                    self.act("first", "claim_season_reward", status=201, **claim)
                dropped.assert_called_once_with(201, receipt)

        with closing(sqlite3.connect(self.database)) as database:
            self.assertEqual(
                database.execute("SELECT id, finished, left_by FROM local_rounds").fetchall(),
                [(pending["id"], 1, None)],
            )
            self.assertEqual(
                database.execute("""
                SELECT season_id, character_id, item, quantity FROM local_round_season_receipts
            """).fetchall(),
                [(claim["season_id"], first["id"], "tonic", 1)],
            )

        with self.serve(round_seasons=windows):
            self.enter("first", first)
            self.enter("second", second)
            self.assertEqual(self.act("first", "claim_season_reward", **claim), receipt)
            self.assertEqual(
                self.act("second", "claim_season_reward", status=409, **claim),
                {"error": "round_season_reward_ineligible"},
            )
            finished = scored | {
                "status": "finished",
                "remaining": 0,
                "result": {"winner_id": first["id"], "draw": False},
                "ball": scored["ball"] | {"turn_id": None},
            }
            for account, quantity in (("first", 2), ("second", 1)):
                self.assertEqual(self.rounds(account), [finished])
                state = self.call("GET", "/world/state", self.tokens[account])
                self.assertEqual(state["campaign"]["items"], {"tonic": quantity})
            board = self.call("GET", f"{ROUTE}/leaderboard", self.tokens["second"])
            self.assertEqual(board["current"]["leaders"], [])
            self.assertEqual(
                board["last_finished"]["leaders"],
                [
                    {"character_id": first["id"], "rank": 1, "wins": 1, "losses": 0, "draws": 0},
                    {"character_id": second["id"], "rank": 2, "wins": 0, "losses": 1, "draws": 0},
                ],
            )

    def test_ineligible_claim_settles_expired_round_before_reconnect(self):
        """Keep the due outcome when the first claim is from the losing role."""
        window = {"starts_at": 10_000, "ends_at": 10_005, "reward": "tonic"}
        claim = {"season_id": "10000:10005"}
        with self.serve(round_seasons=[window]):
            first, second = self.enter("first"), self.enter("second")
            pending = self.act("first", "invite", target=second["id"], seasonal=True, status=201)["round"]
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            self.act("first", "score", round_id=started["id"], marker=started["marker"])

            self.now = 10_005
            self.assertEqual(
                self.act("second", "claim_season_reward", status=409, **claim),
                {"error": "round_season_reward_ineligible"},
            )
            with closing(sqlite3.connect(self.database)) as database:
                stored = database.execute("SELECT finished, first_score, second_score FROM local_rounds").fetchone()
                self.assertEqual(stored, (1, 1, 0))
                self.assertEqual(database.execute("SELECT COUNT(*) FROM local_round_season_receipts").fetchone(), (0,))

        with self.serve(round_seasons=[window]):
            self.enter("first", first)
            self.enter("second", second)
            (finished,) = self.rounds("second")
            self.assertEqual((finished["status"], finished["remaining"]), ("finished", 0))
            self.assertEqual(finished["result"], {"winner_id": first["id"], "draw": False})
            self.assertEqual(self.rounds("first"), [finished])
            receipt = {"reward": {**claim, "character_id": first["id"], "item": "tonic", "quantity": 1}}
            self.assertEqual(self.act("first", "claim_season_reward", status=201, **claim), receipt)
            self.assertEqual(self.act("first", "claim_season_reward", **claim), receipt)
            items = self.call("GET", "/world/state", self.tokens["first"])["campaign"]["items"]
            self.assertEqual(items, {"tonic": 2})

    def test_claim_can_be_retried_after_a_receipt_write_failure(self):
        """Rollback the prize and due outcome together when recording a receipt fails."""
        window = {"starts_at": 10_000, "ends_at": 10_005}
        with self.serve(round_seasons=[window]):
            first = self.enter("first")
            second = self.enter("second")
            pending = self.act("first", "invite", target=second["id"], seasonal=True, status=201)["round"]
            started = self.act("second", "accept", round_id=pending["id"])["round"]
            self.act("first", "score", round_id=started["id"], marker=started["marker"])

        self.now = 10_005
        with self.serve(round_seasons=[window | {"reward": "tonic"}]):
            self.enter("first", first)
            with closing(sqlite3.connect(self.database)) as database:
                database.execute("""
                    CREATE TRIGGER skip_season_receipt BEFORE INSERT ON local_round_season_receipts
                    BEGIN SELECT RAISE(IGNORE); END
                """)
            claim = {"season_id": "10000:10005"}
            self.assertEqual(
                self.act("first", "claim_season_reward", **claim, status=503), {"error": "storage_unavailable"}
            )
            self.assertEqual(self.call("GET", "/world/state", self.tokens["first"])["campaign"]["items"], {"tonic": 1})
            with closing(sqlite3.connect(self.database)) as database:
                self.assertEqual(database.execute("SELECT finished FROM local_rounds").fetchone(), (0,))
                database.execute("DROP TRIGGER skip_season_receipt")
            receipt = self.act("first", "claim_season_reward", **claim, status=201)
            self.assertEqual(
                receipt, {"reward": {**claim, "character_id": first["id"], "item": "tonic", "quantity": 1}}
            )
            (finished,) = self.rounds("first")
            self.assertEqual(finished["result"], {"winner_id": first["id"], "draw": False})
            self.assertEqual(self.call("GET", "/world/state", self.tokens["first"])["campaign"]["items"], {"tonic": 2})

        with self.serve(round_seasons=[window | {"reward": "tonic"}]):
            self.enter("first", first)
            self.enter("second", second)
            self.assertEqual(self.act("first", "claim_season_reward", **claim), receipt)
            for account, wins, losses in (("first", 1, 0), ("second", 0, 1)):
                view = self.call("GET", ROUTE, self.tokens[account])
                self.assertEqual(view["rounds"], [finished])
                self.assertEqual(
                    view["season"],
                    {
                        "current": None,
                        "last_finished": {
                            **window,
                            "id": claim["season_id"],
                            "wins": wins,
                            "losses": losses,
                            "draws": 0,
                        },
                    },
                )
            self.assertEqual(self.call("GET", "/world/state", self.tokens["first"])["campaign"]["items"], {"tonic": 2})

    def test_unrewarded_season_keeps_its_existing_response(self):
        """Reject a new claim without changing the existing season summary."""
        windows = [{"starts_at": 9_900, "ends_at": 10_000}]
        with self.serve(round_seasons=windows):
            self.enter("first")
            self.assertEqual(
                self.act("first", "claim_season_reward", season_id={}, status=400),
                {"error": "invalid_round_season_claim"},
            )
            self.assertEqual(
                self.act("first", "claim_season_reward", season_id="9900:10000", status=404),
                {"error": "round_season_reward_not_found"},
            )
            self.assertEqual(
                self.call("GET", ROUTE, self.tokens["first"]),
                {
                    "rounds": [],
                    "season": {
                        "current": None,
                        "last_finished": {"id": "9900:10000", **windows[0], "wins": 0, "losses": 0, "draws": 0},
                    },
                },
            )

    def test_claims_both_finished_windows_after_rotating_the_profile(self):
        """Claim a missed old reward after winning in the next rewarded window."""
        old = {"starts_at": 9_900, "ends_at": 10_005, "reward": "tonic"}
        new = {"starts_at": 10_005, "ends_at": 10_100, "reward": "tonic"}
        with self.serve(round_seasons=[old]):
            first, second = self.enter("first"), self.enter("second")
            invited = self.act(
                "first", "invite", target=second["id"], seasonal=True, finish_on_marker=True, status=201
            )["round"]
            active = self.act("second", "accept", round_id=invited["id"])["round"]
            old_result = self.act("first", "score", round_id=active["id"], marker=active["marker"])["round"]

        self.now = 10_005
        with self.serve(round_seasons=[old, new]):
            self.enter("first", first)
            self.enter("second", second)
            invited = self.act(
                "first", "invite", target=second["id"], seasonal=True, finish_on_marker=True, status=201
            )["round"]
            active = self.act("second", "accept", round_id=invited["id"])["round"]
            new_result = self.act("first", "score", round_id=active["id"], marker=active["marker"])["round"]
            self.now = 10_100
            for result in (new_result, old_result):
                season_id = result["season_id"]
                receipt = {
                    "reward": {"season_id": season_id, "character_id": first["id"], "item": "tonic", "quantity": 1}
                }
                self.assertEqual(self.act("first", "claim_season_reward", season_id=season_id, status=201), receipt)
                self.assertEqual(self.act("first", "claim_season_reward", season_id=season_id), receipt)
            self.assertEqual(self.rounds("first"), [old_result, new_result])
            self.assertEqual(self.call("GET", "/world/state", self.tokens["first"])["campaign"]["items"], {"tonic": 3})

    def test_replays_receipt_but_refuses_new_claim_when_reward_is_removed(self):
        """Preserve historical rounds and an issued receipt across profile changes."""
        bounds = {"starts_at": 9_900, "ends_at": 10_005}
        old = bounds | {"reward": "tonic"}
        with self.serve(round_seasons=[old]):
            roles = {player: self.enter(player) for player in ("first", "second")}
            for winner in roles:
                invited = self.act(
                    "first", "invite", target=roles["second"]["id"], seasonal=True, finish_on_marker=True, status=201
                )["round"]
                active = self.act("second", "accept", round_id=invited["id"])["round"]
                self.act(winner, "score", round_id=active["id"], marker=active["marker"])
            history = self.rounds("first")
            self.now = 10_005
            receipt = self.act("first", "claim_season_reward", season_id="9900:10005", status=201)

        for windows in ([bounds], [{"starts_at": 10_005, "ends_at": 10_100, "reward": "tonic"}], None):
            with self.subTest(windows=windows), self.serve(round_seasons=windows):
                for player, role in roles.items():
                    self.enter(player, role)
                    self.assertEqual(self.rounds(player), history)
                self.assertEqual(self.act("first", "claim_season_reward", season_id="9900:10005"), receipt)
                self.assertEqual(
                    self.act("second", "claim_season_reward", season_id="9900:10005", status=404),
                    {"error": "round_season_reward_not_found"},
                )
                for player, count in (("first", 2), ("second", 1)):
                    state = self.call("GET", "/world/state", self.tokens[player])
                    self.assertEqual(state["campaign"]["items"], {"tonic": count})

    def test_rejects_unknown_season_rewards(self):
        """Accept only the configured tutorial prize."""
        old = {"starts_at": 9_900, "ends_at": 10_000, "reward": "tonic"}
        for windows in ([old | {"reward": None}], [old | {"reward": "missing-item"}]):
            with self.subTest(windows=windows), self.assertRaises(ValueError):
                with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS, round_seasons=windows):
                    pass
