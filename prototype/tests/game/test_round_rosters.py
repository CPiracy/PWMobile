"""Exercise durable rosters and possession in shared local ball rounds."""

import sqlite3
import unittest
from contextlib import closing

from pwm.game import local_round
from pwm.game.local_rules import RuleError

FIRST = (3, 5, 1)
SECOND = (6, 4, 2)
NOW = 10_000
ROSTER = [(3, 1, 0), (1, 1, 0), (5, 1, 0), (6, 2, 0), (2, 2, 0), (4, 2, 0)]


class TeamRoundTest(unittest.TestCase):
    """Use a real SQLite connection for round actions and membership checks."""

    def setUp(self):
        """Initialize an isolated world with six participants and spare roles."""
        self.database = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.database.row_factory = sqlite3.Row
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY, account_id INTEGER)")
        with self.database:
            self.database.executemany("INSERT INTO characters VALUES (?, ?)", ((role, role) for role in range(1, 13)))
            local_round.initialize(self.database)

    def start(self, first=FIRST, second=SECOND, now=NOW):
        """Create a team round using the same transaction contract as the caller."""
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            return local_round.start_team_round(self.database, first, second, now)

    def act(self, role, action, now=NOW, **body):
        """Apply a local action in a transaction."""
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            return local_round.apply(self.database, role, role, now, {"action": action, **body})

    def snapshot(self, role, now=NOW):
        """Fetch HTTP round state in the caller's immediate transaction."""
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            return local_round.snapshot(self.database, role, now)["rounds"]

    def test_start_stores_one_ordered_roster_for_all_members(self):
        """Create a playable match visible to exactly the six members."""
        round_id = self.start()
        for role in FIRST + SECOND:
            with self.subTest(role=role):
                row = local_round.owned_round(self.database, role, round_id)
                self.assertEqual(row["deadline"], NOW + local_round.ROUND_SECONDS)
                self.assertEqual(local_round.active_ball_round(self.database, role, NOW), round_id)
                self.assertEqual(local_round.ball_roster(self.database, row), ROSTER)
        self.assertIsNone(local_round.active_ball_round(self.database, 7, NOW))
        with self.assertRaisesRegex(RuleError, "round_not_found"):
            local_round.owned_round(self.database, 7, round_id)

    def test_rejects_overlapping_rounds_in_both_directions(self):
        """Block current collisions while allowing expired participants to replay."""
        first_id = self.start()
        self.assertTrue(local_round.has_active_round(self.database, (7, 8, 5), NOW))
        self.assertFalse(local_round.has_active_round(self.database, (7, 8, 9), NOW))
        for first, second in ((FIRST, (7, 8, 9)), ((7, 8, 5), (9, 10, 11)), (FIRST, (1, 7, 8))):
            with self.subTest(first=first, second=second), self.assertRaises(RuleError):
                self.start(first, second)
        _, response = self.act(5, "invite", target=7, mode="ball")
        with self.assertRaises(RuleError):
            self.act(7, "accept", round_id=response["round"]["id"])
        self.assertEqual(self.database.execute("SELECT count(*) FROM local_round_members").fetchone()[0], 6)
        new_id = self.start(now=NOW + local_round.ROUND_SECONDS)
        self.assertNotEqual(first_id, new_id)
        self.assertEqual(local_round.active_ball_round(self.database, 5, NOW + local_round.ROUND_SECONDS), new_id)

    def test_start_rejects_active_private_round(self):
        """Recognize membership in an older pair without inserting any team rows."""
        _, invited = self.act(5, "invite", target=7, mode="ball")
        round_id = invited["round"]["id"]
        self.act(7, "accept", round_id=round_id)
        with self.assertRaises(RuleError):
            self.start()
        row = local_round.owned_round(self.database, 5, round_id)
        self.assertEqual(local_round.ball_roster(self.database, row), [(5, 1, 0), (7, 2, 0)])
        self.assertEqual(self.database.execute("SELECT count(*) FROM local_rounds").fetchone()[0], 1)

    def test_opposing_teammate_snatches_and_scores_for_own_side(self):
        """Let a teammate gain possession, shoot toward the opponent, and earn the goal."""
        round_id = self.start()
        with self.assertRaisesRegex(RuleError, "round_ball_already_controlled"):
            self.act(5, "snatch_ball", round_id=round_id, version=0)
        status, response = self.act(4, "snatch_ball", round_id=round_id, version=0)
        self.assertEqual((status, response["round"]["ball"]["turn_id"]), (200, 4))
        for moment, version in enumerate((1, 3, 5)):
            with self.database:
                self.database.execute("BEGIN IMMEDIATE")
                row = local_round.owned_round(self.database, 4, round_id)
                local_round.shoot_ball(self.database, row, 4, NOW + moment)
            if version != 5:
                self.act(4, "snatch_ball", NOW + moment, round_id=round_id, version=version + 1)
        row = local_round.owned_round(self.database, 4, round_id)
        self.assertEqual(local_round.ball_scores(row), [3, 0, 1])
        self.assertEqual(local_round.ball_roster(self.database, row), [*ROSTER[:-1], (4, 2, 1)])

    def test_departure_revokes_access_and_reassigns_possession_until_side_empty(self):
        """Continue after the leader and a teammate depart, then award a forfeit."""
        round_id = self.start()
        for role, next_holder in ((3, 1), (1, 5)):
            with self.subTest(role=role):
                status, response = self.act(role, "leave", round_id=round_id)
                self.assertEqual((status, response["round"]["status"]), (200, "active"))
                self.assertEqual(response["round"]["ball"]["turn_id"], next_holder)
                self.assertIsNone(local_round.active_ball_round(self.database, role, NOW))
                with self.assertRaisesRegex(RuleError, "round_not_found"):
                    self.act(role, "protect_ball", round_id=round_id, version=0)
        status, response = self.act(5, "leave", round_id=round_id)
        self.assertEqual((status, response["round"]["status"]), (200, "finished"))
        self.assertEqual(response["round"]["result"]["winner_id"], SECOND[0])
        self.assertIsNone(local_round.active_ball_round(self.database, SECOND[0], NOW))

    def test_http_views_share_the_roster_and_hide_live_play_after_departure(self):
        """Show team totals and personal scores, with departed members seeing finished history."""
        round_id = self.start()
        _, response = self.act(4, "snatch_ball", round_id=round_id, version=0)
        match = response["round"]
        self.assertEqual(
            match["players"], [{"character_id": role, "side": side, "score": goals} for role, side, goals in ROSTER]
        )
        self.assertEqual(match["team_scores"], [{"side": 1, "score": 0}, {"side": 2, "score": 0}])
        self.assertEqual(self.snapshot(1), [match])
        self.act(1, "leave", round_id=round_id)
        self.assertEqual(self.snapshot(1), [])
        self.assertEqual(self.snapshot(7), [])
        history = self.snapshot(1, NOW + local_round.ROUND_SECONDS)
        self.assertEqual([round_view["status"] for round_view in history], ["finished"])
