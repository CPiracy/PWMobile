"""Drive the neutral API probe with deterministic Android and HTTP fixtures."""

import json
import socket
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.request import urlopen
from xml.etree import ElementTree

from diagnostic_android.ui_api_probe import PACKAGE, bootstrap_fixture, main, parse_layout, run_probe, write_report


def layout(result="", *, enabled=True, package=PACKAGE):
    """Render a synthetic hierarchy using the diagnostic app's labels.

    Args:
        result: Text of the current response, if any.
        enabled: Whether the probe can press the button.
        package: Package name as reported by Android.

    Returns:
        Bytes matching UIAutomator's hierarchy and status trailer.
    """
    root = ElementTree.Element("hierarchy")
    ElementTree.SubElement(
        root,
        "node",
        {
            "package": package,
            "class": "android.widget.Button",
            "text": "Проверить API",
            "enabled": str(enabled).lower(),
            "bounds": "[20,40][220,100]",
        },
    )
    ElementTree.SubElement(root, "node", {"package": package, "text": result})
    return ElementTree.tostring(root, encoding="utf-8") + b"\nUI hierchary dumped to: /dev/tty\n"


class FakeDevice:
    """Model the published test APK's UI and one guest reverse mapping."""

    def __init__(self, *, failure=False, existing=None, corrupt_layout=False):
        """Configure the synthetic ADB connection.

        Args:
            failure: Leave the previous response visible when disconnected.
            existing: Reverse target that belongs to a different process.
            corrupt_layout: Send unusable UIAutomator output.
        """
        self.failure = failure
        self.target = existing
        self.corrupt_layout = corrupt_layout
        self.result = ""
        self.running = False
        self.taps = 0
        self.calls = []

    def call(self, *args, timeout=8):
        """Simulate one supported command or return data from the real fixture.

        Args:
            *args: Command and arguments presented by the runner.
            timeout: Deadline accepted to match the real connection interface.

        Returns:
            The simulated ADB standard output as bytes.

        Raises:
            AssertionError: The runner invoked a command outside this fixture.
        """

        self.calls.append(args)
        if args == ("reverse", "--list"):
            return f"emulator-5624 tcp:18061 {self.target}\n".encode() if self.target else b""
        if args[:2] == ("reverse", "--no-rebind"):
            self.target = args[-1]
        elif args[:2] == ("reverse", "--remove"):
            self.target = None
        elif args[:3] == ("shell", "am", "start"):
            self.running = True
        elif args[:3] == ("shell", "am", "force-stop"):
            self.running = False
        elif args == ("shell", f"pidof {PACKAGE} || true"):
            return b"1010\n" if self.running else b""
        elif args == ("exec-out", "uiautomator", "dump", "/dev/tty"):
            return b"UI automation busy" if self.corrupt_layout else layout(self.result)
        elif args == ("exec-out", "screencap", "-p"):
            return b"\x89PNG\r\n\x1a\nfixture"
        elif args[:3] == ("shell", "input", "tap"):
            self.taps += 1
            if self.target:
                port = self.target.split(":")[1]
                with urlopen(f"http://127.0.0.1:{port}/bootstrap", timeout=2) as response:
                    self.result = "11 мс\nHTTP 200\n" + response.read().decode()
            elif not self.failure:
                self.result = "6 мс\nОшибка запроса\nConnection refused by fixture"
        else:
            raise AssertionError(f"Unexpected command {args!r}")
        return b""


class AndroidUiProbeTest(unittest.TestCase):
    def test_requires_an_existing_adb_server_before_invoking_adb(self):
        """Report an absent ADB listener without the client's automatic startup."""
        with TemporaryDirectory() as directory:
            output = Path(directory) / "results"
            with patch("socket.create_connection", side_effect=ConnectionRefusedError), patch("subprocess.run") as adb:
                result = main(["--adb-port", "5065", "--serial", "emulator-5624", "--out", str(output)])
            checks = json.loads((output / "summary.json").read_text(encoding="utf-8"))["checks"]
        self.assertNotEqual(result, 0)
        self.assertIn("Start the dedicated ADB server", checks[0]["detail"])
        adb.assert_not_called()

    def test_interrupt_records_a_failure_and_cleans_up_the_current_phase(self):
        """Retain the cancellation and cleanup results after an interrupted UI read."""
        device = FakeDevice()
        with (
            TemporaryDirectory() as directory,
            patch("diagnostic_android.ui_api_probe.check_view", side_effect=KeyboardInterrupt),
        ):
            try:
                rows = run_probe(device, Path(directory), timeout=0.25)
            except KeyboardInterrupt:
                self.fail("The interrupted check must be reported")
        self.assertEqual(
            [(row["name"], row["status"]) for row in rows], [("cancelled", "failed"), ("cleanup", "passed")]
        )
        self.assertFalse(device.running)
        self.assertIsNone(device.target)

    def test_incomplete_http_request_does_not_block_an_independent_request(self):
        """Keep the fixture responsive while another loopback peer sends partial headers."""
        with bootstrap_fixture() as port, socket.create_connection(("127.0.0.1", port), timeout=1):
            with urlopen(f"http://127.0.0.1:{port}/bootstrap", timeout=0.5) as response:
                self.assertEqual(json.load(response), {"fixture": "local", "visit": 1})

    def test_selects_an_enabled_button_only_in_the_authorized_package(self):
        """Ignore a disabled button and nodes owned by another package."""
        button, texts = parse_layout(layout("17 мс\nHTTP 200"), PACKAGE)
        self.assertEqual(button, (120, 70))
        self.assertIn("17 мс\nHTTP 200", texts)
        self.assertIsNone(parse_layout(layout(enabled=False), PACKAGE)[0])
        self.assertEqual(parse_layout(layout(package="other.fixture"), PACKAGE), (None, []))

    def test_runs_three_visible_outcomes_and_restores_its_mapping_and_app(self):
        """Record fresh successful visits around the visible failure and clean up."""
        device = FakeDevice()
        with TemporaryDirectory() as directory:
            output = Path(directory)
            rows = run_probe(device, output, timeout=0.25)
            write_report(output, {"android_api": 34}, rows)
            report = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            junit = ElementTree.parse(output / "junit.xml").getroot()
            self.assertEqual(
                [row["name"] for row in report["checks"]], ["connected", "disconnected", "recovered", "cleanup"]
            )
            self.assertEqual([row.get("app_elapsed_ms") for row in report["checks"][:3]], [11, 6, 11])
            self.assertEqual([row.get("visit") for row in report["checks"][:3]], [1, None, 2])
            self.assertIn("Connection refused", report["checks"][1]["observed"])
            self.assertEqual(junit.attrib["failures"], "0")
            self.assertEqual(len(list(output.glob("*.png"))), 3)
        self.assertEqual(device.taps, 3)
        self.assertFalse(device.running)
        self.assertIsNone(device.target)

    def test_preserves_an_existing_route_and_does_not_start_the_app(self):
        """Reject a probe that would overwrite another ADB reverse route."""
        device = FakeDevice(existing="tcp:4444")
        with TemporaryDirectory() as directory:
            rows = run_probe(device, Path(directory), timeout=0.25)
        self.assertEqual(rows[0]["status"], "failed")
        self.assertIn("already mapped", rows[0]["detail"])
        self.assertEqual(device.calls, [("reverse", "--list")])
        self.assertEqual(device.target, "tcp:4444")

    def test_timing_out_is_a_visible_failure_with_cleanup(self):
        """Report a stale screen, skip recovery, and clean up the probe."""
        device = FakeDevice(failure=True)
        with TemporaryDirectory() as directory:
            output = Path(directory)
            rows = run_probe(device, output, timeout=0.25)
            write_report(output, {}, rows)
            junit = ElementTree.parse(output / "junit.xml").getroot()
            self.assertEqual(junit.attrib["failures"], "1")
            self.assertEqual(rows[1]["status"], "failed")
            self.assertEqual(rows[2]["status"], "skipped")
            self.assertTrue((output / "disconnected.png").exists())
        self.assertFalse(device.running)
        self.assertIsNone(device.target)

    def test_leaves_the_app_alone_when_it_already_has_an_active_session(self):
        """Reject a probe that would interrupt an existing app session."""
        device = FakeDevice()
        device.running = True
        with TemporaryDirectory() as directory:
            rows = run_probe(device, Path(directory), timeout=0.25)
        self.assertIn("already running", rows[0]["detail"])
        self.assertTrue(device.running)
        self.assertIsNone(device.target)

    def test_rejects_malformed_hierarchy(self):
        """Report unusable UIAutomator output and still release the route."""
        device = FakeDevice(corrupt_layout=True)
        with TemporaryDirectory() as directory:
            rows = run_probe(device, Path(directory), timeout=0.25)
        self.assertEqual(rows[0]["status"], "failed")
        self.assertIn("did not return a UI hierarchy", rows[0]["detail"])
        self.assertEqual(rows[-1]["status"], "passed")
        self.assertFalse(device.running)
        self.assertIsNone(device.target)
