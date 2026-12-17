"""Check the two-device driver's actions independently of Android timing and UI rendering."""

import unittest
from unittest.mock import Mock, patch

import two
from launcher import Launcher


class TransferTest(unittest.TestCase):
    """Keep the original plain scenario and the longer paired-code return path distinct."""

    def test_explicit_plays_and_sign_out_order(self):
        """Check visible transitions in order, including cold restarts after displacement."""
        for paired, owners, restarts, exits in ((False, "ABAA", "AA", "BA"), (True, "ABABB", "ABAB", "AB")):
            with self.subTest(paired=paired), patch.object(two, "time") as clock, patch("builtins.print"):
                clock.monotonic.side_effect = [100, 101, 131]
                trace = Mock()
                a, b = Mock(spec=Launcher), Mock(spec=Launcher)
                trace.attach_mock(a, "A")
                trace.attach_mock(b, "B")
                two.exercise(a, b, paired_codes=paired)
                clicks = [(path[0], args[0]) for path, args, kw in trace.mock_calls if kw.get("tap")]
                self.assertEqual("".join(seat for seat, key in clicks if key == "play"), owners)
                self.assertEqual("".join(seat for seat, key in clicks if key == "sign_out"), exits)
                cold = [path[0] for path, _, kw in trace.mock_calls if path.endswith(".launch") and not kw]
                self.assertEqual("".join(cold), restarts + "AB")
                self.assertEqual(a.exercise.call_count, 1)
                self.assertEqual(b.exercise.call_count, 1)
                if paired:
                    clock.sleep.assert_any_call(30)
                    a.exercise.assert_called_once_with("first-totp")
                    b.exercise.assert_called_once_with("second-totp")

    def test_first_interval_cannot_admit_both_devices(self):
        """Stop before attempting a second sign-in if the wait finishes too early."""
        a, b = Mock(spec=Launcher), Mock(spec=Launcher)
        with patch.object(two, "time") as clock, patch("builtins.print"):
            clock.monotonic.side_effect = [100, 101, 129.999]
            with self.assertRaisesRegex(RuntimeError, "second sample"):
                two.exercise(a, b, paired_codes=True)
        b.exercise.assert_not_called()
