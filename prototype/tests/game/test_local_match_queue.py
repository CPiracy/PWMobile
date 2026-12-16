"""Exercise the local party matchmaking queue."""

import unittest
from dataclasses import replace
from unittest.mock import Mock

from pwm.game.local_match_queue import MatchQueue, PartyEntry


class MatchQueueTest(unittest.TestCase):
    def setUp(self):
        """Prepare two parties in one lobby."""
        self.queue = MatchQueue()
        self.first = PartyEntry(1, 0, ((3, "a"), (1, "b"), (2, "c")), (10, 20))
        self.second = PartyEntry(2, 0, ((4, "d"), (5, "e"), (6, "f")), (10, 20))
        self.third = PartyEntry(3, 0, ((7, "g"), (8, "h"), (9, "i")), (10, 20))
        self.valid = Mock(return_value=True)
        self.admit = Mock(return_value=True)

    def test_match_preserves_leader_order_and_consumes_both_parties(self):
        """Admit the waiting party first and clear the completed pair."""
        self.assertEqual(self.first.role_ids, (3, 1, 2))
        self.assertFalse(self.queue.offer(self.first, 0, self.valid, self.admit))
        self.assertTrue(self.queue.offer(self.second, 1, self.valid, self.admit))
        self.assertFalse(self.queue.offer(self.third, 2, self.valid, self.admit))
        self.admit.assert_called_once_with(self.first, self.second)

    def test_lobby_and_overlapping_roles_limit_compatibility(self):
        """Match the oldest compatible party regardless of other lobby entries."""
        other_lobby = PartyEntry(4, 0, ((10, "j"), (11, "k"), (12, "l")), (10, 21))
        overlapping = replace(self.second, members=((1, "new"), (5, "e"), (6, "f")))
        for entry in (other_lobby, self.first, overlapping):
            self.assertFalse(self.queue.offer(entry, 0, self.valid, self.admit))
        self.assertTrue(self.queue.offer(self.third, 1, self.valid, self.admit))
        self.admit.assert_called_once_with(self.first, self.third)

    def test_repeated_offer_does_not_extend_expiration(self):
        """Expire the original offer at 120 seconds even after a retry."""
        self.assertFalse(self.queue.offer(self.first, 0, self.valid, self.admit))
        self.assertFalse(self.queue.offer(self.first, 119, self.valid, self.admit))
        self.assertFalse(self.queue.offer(self.second, 120, self.valid, self.admit))
        self.assertTrue(self.queue.offer(self.third, 121, self.valid, self.admit))
        self.admit.assert_called_once_with(self.second, self.third)

    def test_changed_offer_replaces_previous_snapshot(self):
        """Admit only the latest offered membership and revision of a party."""
        updated = replace(self.first, revision=1, members=((3, "a"), (1, "new"), (2, "c")))
        self.assertFalse(self.queue.offer(self.first, 0, self.valid, self.admit))
        self.assertFalse(self.queue.offer(updated, 1, self.valid, self.admit))
        self.assertTrue(self.queue.offer(self.second, 2, self.valid, self.admit))
        self.assertFalse(self.queue.offer(self.third, 3, self.valid, self.admit))
        self.admit.assert_called_once_with(updated, self.second)

    def test_invalid_snapshots_are_discarded(self):
        """Reject invalid waiting and incoming entries without calling admission."""
        self.assertFalse(self.queue.offer(self.first, 0, self.valid, self.admit))
        self.valid.side_effect = lambda entry: entry == self.third
        self.assertFalse(self.queue.offer(self.second, 1, self.valid, self.admit))
        self.assertFalse(self.queue.offer(self.third, 2, self.valid, self.admit))
        self.valid.side_effect = None
        self.assertTrue(self.queue.offer(self.second, 3, self.valid, self.admit))
        self.admit.assert_called_once_with(self.third, self.second)

    def test_parties_require_three_distinct_roles(self):
        """Reject undersized and duplicate-role entries even if validation accepts them."""
        entries = (
            replace(self.first, members=self.first.members[:2]),
            replace(self.first, members=(self.first.members[0],) * 3),
        )
        for entry in entries:
            with self.subTest(entry=entry):
                self.assertFalse(self.queue.offer(entry, 0, self.valid, self.admit))
        self.assertFalse(self.queue.offer(self.second, 1, self.valid, self.admit))
        self.admit.assert_not_called()

    def test_failed_admission_preserves_waiting_party(self):
        """Keep the waiting party at the front after a rejection or an exception."""
        for failure in (False, RuntimeError("admission interrupted")):
            with self.subTest(failure=failure):
                queue = MatchQueue()
                admit = Mock(side_effect=(failure, True))
                self.assertFalse(queue.offer(self.first, 0, self.valid, admit))
                if isinstance(failure, Exception):
                    with self.assertRaises(RuntimeError):
                        queue.offer(self.second, 1, self.valid, admit)
                else:
                    self.assertFalse(queue.offer(self.second, 1, self.valid, admit))
                self.assertTrue(queue.offer(self.third, 2, self.valid, admit))
                self.assertEqual(admit.call_args.args, (self.first, self.third))
                self.assertFalse(queue.offer(self.first, 3, self.valid, admit))
