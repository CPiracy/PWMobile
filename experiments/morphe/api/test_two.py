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

    def test_ticket_replies_must_belong_to_distinct_clicks(self):
        """Detect hidden automatic admission even when the ticket total is unchanged."""
        clicks = [(100, 160), (250, 300)]
        valid = ["REPLY 150 /session/ticket 201", "REPLY 275 /session/ticket 201"]
        two.verify_tickets(["READY plain", "REPLY 85 /session/refresh 200", *valid], clicks)
        for replies in (
            [],
            valid[:1],
            [*valid, "REPLY 285 /session/ticket 201"],
            ["REPLY 90 /session/ticket 201", valid[1]],
            [valid[0], "REPLY 151 /session/ticket 201"],
            [valid[0], "REPLY 265 /session/ticket 401"],
            [valid[0], "REPLY 265 /session/ticket"],
            [valid[0], "REPLY 315 /session/ticket 201"],
        ):
            with self.subTest(replies=replies), self.assertRaises(RuntimeError):
                two.verify_tickets(replies, clicks)


class ServerPreferenceTest(unittest.TestCase):
    """Check remembered host state from visible UI even when its label is unchanged."""

    def test_require_the_actual_server_checkbox_state(self):
        """Detect a lost preference, including a noninteractive copy of the same text."""
        with patch("launcher.check_avd"):
            device = Launcher(["adb"])
        for label in device.labels["remember_server"]:
            for checked in (True, False):
                with self.subTest(label=label, checked=checked):
                    xml = (
                        '<hierarchy><node package="lab.pwm.practice" class="android.widget.CheckBox" '
                        f'text="{label}" checkable="true" checked="{str(checked).lower()}" /></hierarchy>'
                    )
                    with patch.object(device, "command", return_value=xml):
                        device.find("remember_server", checked=checked)
                        with self.assertRaises(RuntimeError):
                            device.find("remember_server", checked=not checked)
                    with (
                        patch.object(
                            device, "command", return_value=xml.replace('checkable="true"', 'checkable="false"')
                        ),
                        self.assertRaises(RuntimeError),
                    ):
                        device.find("remember_server", checked=checked)
