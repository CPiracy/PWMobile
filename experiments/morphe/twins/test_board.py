"""Verify the offline, two-installation exercise's shared board."""

import tempfile
import unittest
from pathlib import Path

from board import Board


class BoardTest(unittest.TestCase):
    """Use only the two synthetic seats A and B."""

    def setUp(self):
        """Give each test an empty, temporary SQLite board."""
        path = self.enterContext(tempfile.TemporaryDirectory())
        self.board = Board(Path(path) / "state.db")

    def test_only_admission_moves_play(self):
        """Verify that accepting a pending request transfers play and notifies once."""
        self.board.apply("A", "code")
        self.board.apply("A", "play")
        self.assertEqual(self.board.apply("A", "accept"), ("playing", "A", 0))
        self.assertEqual(self.board.apply("B", "code"), ("ready", "A", 0))
        self.assertEqual(self.board.apply("B", "accept"), ("ready", "A", 0))
        self.assertEqual(self.board.apply("B", "play"), ("pending", "A", 0))
        self.assertEqual(self.board.apply("B", "accept"), ("playing", "B", 0))
        self.assertEqual(self.board.apply("A", "resume"), ("replaced", "B", 0))
        self.assertEqual(self.board.apply("A", "resume"), ("ready", "B", 0))
        self.assertEqual(self.board.apply("A", "accept"), ("ready", "B", 0))

    def test_reopen_clock_and_independent_forgetting(self):
        """Check that only the inactive seat expires after reopening and advancing time."""
        for seat in ("A", "B"):
            self.board.apply(seat, "code")
        self.board.advance()
        self.board = Board(self.board.path)
        self.assertEqual(self.board.apply("B", "resume"), ("ready", "-", 2))
        self.board.advance()
        self.assertEqual(self.board.apply("A", "resume"), ("login", "-", 4))
        self.assertEqual(self.board.apply("B", "resume"), ("ready", "-", 4))
        self.board.apply("B", "logout")
        self.assertEqual(self.board.apply("B", "resume"), ("login", "-", 4))

    def test_no_unknown_commands(self):
        """Reject unknown seats and actions, including client-side clock changes."""
        for seat, action in [("A", "advance"), ("C", "code"), ("A", "")]:
            with self.assertRaises(ValueError):
                self.board.apply(seat, action)
