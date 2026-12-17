"""Check the first-contact lesson independently of UI Automator."""

import unittest
from unittest.mock import Mock, patch

from approval import check_replies, exercise, fingerprint_labels
from launcher import Launcher


class ApprovalTest(unittest.TestCase):
    """The preview is insufficient evidence of the full digest or of server consent."""

    def test_preview_and_four_rows(self):
        """Keep both localized previews but also check all 32 bytes including the middle."""
        with patch("launcher.check_avd"):
            device = Launcher(["adb"])
        digest = bytes(range(32))
        fingerprint_labels(device, digest)
        for label in device.labels["fingerprint"]:
            self.assertIn(f"{label} 00010203…1c1d1e1f", device.labels["preview"])
        self.assertEqual(
            device.labels["digest"],
            {"00 01 02 03 04 05 06 07\n08 09 0a 0b 0c 0d 0e 0f\n10 11 12 13 14 15 16 17\n18 19 1a 1b 1c 1d 1e 1f"},
        )
        with self.assertRaises(ValueError):
            fingerprint_labels(device, digest[:31])

    def test_only_the_expected_calls(self):
        """Reject early requests, extra tickets, missing second factors and unexpected response codes."""
        valid = ["Listening", "REPLY 15 /server 200", "REPLY 21 /session 202"]
        wanted = [("/server", 200), ("/session", 202)]
        check_replies(valid, wanted)
        for lines in (
            valid[:2],
            valid[::-1],
            valid + ["REPLY 22 /session/ticket 201"],
            valid[:2] + ["REPLY 21 /session 201"],
            valid[:2] + ["REPLY bad"],
        ):
            with self.subTest(lines=lines), self.assertRaises(RuntimeError):
                check_replies(lines, wanted)
        check_replies(["Listening"], [])
        with self.assertRaises(RuntimeError):
            check_replies(valid[:2], [])

    def test_only_the_trusted_name_appears_at_login(self):
        """Check the selected origin at consent and the returned name only once confirmed."""
        device = Mock(spec=Launcher)
        device.labels = {}
        log = Mock()
        log.read_text.return_value = ""
        with patch("approval.check_replies"), patch("builtins.print"):
            exercise(device, log)
        screens = [step.args[0] for step in device.find.call_args_list]
        trust = len(screens) - screens[::-1].index("trust") - 1
        self.assertEqual(screens[:trust].count("origin"), 3)
        self.assertNotIn("server_line", screens[:trust])
        self.assertEqual(screens[trust + 1], "server_line")
        self.assertEqual(device.labels["origin"], {"127.0.0.1:19545"})
        self.assertEqual(device.labels["server_line"], {"offline lab · 127.0.0.1:19545"})
