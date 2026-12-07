"""Exercise APK downloads with publisher and ADB fixtures."""

import json
import unittest
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.response import addinfourl
from zipfile import ZipFile

import adbutils
from typer.testing import CliRunner

from client.download.apk_downloader import ApkDownloader
from client.main import app


def shell_result(output: str, returncode: int = 0) -> SimpleNamespace:
    """Supply the part of an ADB shell result used by the downloader.

    Args:
        output: Device command output.
        returncode: Device command exit status.

    Returns:
        An object with output and returncode attributes.
    """
    return SimpleNamespace(output=output, returncode=returncode)


def connected_phone(*responses: SimpleNamespace) -> tuple[Mock, Mock]:
    """Configure an ADB client that returns one test device.

    Use the remote path as file contents so assertions can verify which
    Android paths the downloader selected.

    Args:
        *responses: Shell results consumed in order.

    Returns:
        The mocked ADB client and its device.
    """
    client = Mock()
    client.list.return_value = [SimpleNamespace(serial="phone", state="device")]
    device = client.device.return_value
    device.shell2.side_effect = responses
    device.sync.stat.return_value.size = 0
    device.sync.iter_content.side_effect = lambda remote: (
        chunk for chunk in (remote.encode(),)
    )
    return client, device


def http_response(url: str, content: bytes) -> addinfourl:
    """Create an in-memory response for a publisher URL.

    Args:
        url: Final response URL.
        content: Bytes the response should return.

    Returns:
        A standard urllib response backed by the supplied bytes.
    """
    return addinfourl(BytesIO(content), {}, url)


class ApkDownloadTest(unittest.TestCase):
    """Exercise publisher, ADB, and CLI behavior without network or USB."""

    def setUp(self) -> None:
        """Use a fresh destination for each download scenario."""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.destination = self.root / "apk"

    def run_download(self, *options: str):
        """Invoke the APK command with the test's destination.

        Args:
            *options: Additional CLI options and their values.

        Returns:
            Captured CLI result, including exit status and output.
        """
        return CliRunner().invoke(
            app, ["download", "apk", str(self.destination), *options]
        )

    @patch("shutil.which", return_value=None)
    @patch("adbutils.adb_path", return_value="bundled-adb")
    def test_available_adb_reports_missing_phone_on_stale_path(
        self, _adb_path, _which
    ):
        """Report the device state when ADB is usable outside the shell PATH."""
        client, _ = connected_phone()
        client.list.return_value = []
        with patch("adbutils.AdbClient", return_value=client):
            result = self.run_download()
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("No Android device available via ADB", result.output)
        self.assertNotIn("winget install", result.output)
        self.assertFalse(self.destination.exists())

    @patch("adbutils.adb_path", side_effect=adbutils.AdbError("No ADB"))
    def test_missing_adb_shows_install_commands(self, _adb_path):
        """Show copyable install commands before opening a device."""
        result = self.run_download()
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("ADB executable was not found", result.output)
        self.assertIn("reopen PowerShell after installation", result.output)
        for command in (
            "winget install --id Google.PlatformTools --exact",
            "sudo apt install adb",
            "brew install --cask android-platform-tools",
        ):
            self.assertIn(command, result.output)
        self.assertFalse(self.destination.exists())

    @patch("adbutils.adb_path", return_value="adb")
    def test_unavailable_devices_report_an_action(self, _adb_path):
        """Explain how to get a single ready device before downloading."""
        for states, expected in (
            ([], ("adb devices -l", "host OS", "WSL", "virtual machine")),
            (["unauthorized"], ("accept the USB debugging prompt",)),
            (["offline"], ("Reconnect the device",)),
            (["device", "device"], ("Disconnect the extra devices",)),
        ):
            with self.subTest(states=states):
                client, _ = connected_phone()
                client.list.return_value = [
                    SimpleNamespace(serial=f"device-{index}", state=state)
                    for index, state in enumerate(states)
                ]
                with patch("adbutils.AdbClient", return_value=client):
                    result = self.run_download()
                self.assertNotEqual(result.exit_code, 0)
                for message in expected:
                    self.assertIn(message, result.output)
                client.device.assert_not_called()
                self.assertFalse(self.destination.exists())

    @patch("adbutils.adb_path", return_value="adb")
    def test_unreachable_adb_server_reports_a_command(self, _adb_path):
        """Give a recovery command if the ADB server cannot be reached."""
        client, _ = connected_phone()
        client.list.side_effect = ConnectionRefusedError("ADB server refused")
        with patch("adbutils.AdbClient", return_value=client):
            result = self.run_download()
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("adb start-server", result.output)
        self.assertFalse(self.destination.exists())

    @patch("adbutils.adb_path", return_value="adb")
    def test_missing_app_or_wrong_global_store_fails_before_copy(
        self, _adb_path
    ):
        """Reject a missing package and a Global APK from another store."""
        for responses, expected in (
            ((shell_result("", returncode=1),), "is not installed"),
            (
                (
                    shell_result("package:/data/app/game/base.apk\n"),
                    shell_result(
                        "package:com.pwrd.pwm installer=com.huawei.appmarket\n"
                    ),
                ),
                "from Google Play",
            ),
        ):
            with self.subTest(expected=expected):
                client, device = connected_phone(*responses)
                with patch(
                    "adbutils.AdbClient",
                    return_value=client,
                ):
                    result = self.run_download()
                self.assertNotEqual(result.exit_code, 0)
                self.assertIn(expected, result.output)
                device.sync.iter_content.assert_not_called()
                self.assertFalse(self.destination.exists())

    @patch("adbutils.adb_path", return_value="adb")
    def test_apk_command_tracks_bytes_and_keeps_paths_on_stdout(
        self, _adb_path
    ):
        """Track bytes while preserving the original APK name."""
        client, device = connected_phone(
            shell_result("package:/data/app/game/base.apk\n"),
            shell_result(
                "package:com.pwrd.pwm installer=com.android.vending\n"
            ),
            shell_result(""),
        )
        device.sync.stat.return_value.size = 4
        device.sync.iter_content.side_effect = lambda _: (
            part for part in (b"abc", b"d")
        )
        with (
            patch("adbutils.AdbClient", return_value=client),
            patch("typer.progressbar") as render,
        ):
            result = self.run_download()
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            Path(result.stdout.strip()), self.destination / "base.apk"
        )
        render.assert_called_once()
        self.assertIn("base.apk", render.call_args.kwargs["label"])
        self.assertEqual(render.call_args.kwargs["length"], 4)
        progress = render.return_value.__enter__.return_value
        self.assertEqual(
            [call.args for call in progress.update.call_args_list], [(3,), (1,)]
        )
        self.assertEqual((self.destination / "base.apk").read_bytes(), b"abcd")

    @patch("adbutils.adb_path", return_value="adb")
    def test_collects_all_apks_and_obb_files(self, _adb_path):
        """Preserve split APKs and OBB files in the published bundle."""
        client, device = connected_phone(
            shell_result(
                "package:/data/app/game/base.apk\n"
                "package:/data/app/game/split_config.arm64_v8a.apk\n"
            ),
            shell_result(
                "package:com.pwrd.pwm installer=com.android.vending\n"
            ),
            shell_result(
                "main.252.com.pwrd.pwm.obb\npatch.252.com.pwrd.pwm.obb\nother.txt\n"
            ),
        )
        with patch("adbutils.AdbClient", return_value=client):
            files = ApkDownloader().download("global", self.destination)
        self.assertEqual(
            [file.name for file in files],
            [
                "base.apk",
                "main.252.com.pwrd.pwm.obb",
                "patch.252.com.pwrd.pwm.obb",
                "split_config.arm64_v8a.apk",
            ],
        )
        self.assertEqual(device.sync.iter_content.call_count, 4)
        self.assertEqual(
            (self.destination / "base.apk").read_text(),
            "/data/app/game/base.apk",
        )

    @patch("adbutils.adb_path", return_value="adb")
    def test_adb_uses_the_only_ready_device_for_cn_without_obb(self, _adb_path):
        """Copy CN from the ready device even if it has no OBB files."""
        client, _ = connected_phone(
            shell_result("package:/data/app/game/base.apk\n"),
            shell_result("ls: No such file or directory", returncode=1),
        )
        client.list.return_value.insert(
            0, SimpleNamespace(serial="other-phone", state="offline")
        )
        with patch("adbutils.AdbClient", return_value=client):
            result = self.run_download("--region", "cn", "--adb")
        self.assertEqual(result.exit_code, 0, result.output)
        client.device.assert_called_once_with(serial="phone")
        self.assertEqual(
            [file.name for file in self.destination.iterdir()], ["base.apk"]
        )

    @patch("adbutils.adb_path", return_value="adb")
    def test_failed_pull_leaves_no_partial_bundle(self, _adb_path):
        """Clean up previously copied files after a transfer failure."""
        client, device = connected_phone(
            shell_result(
                "package:/data/app/game/base.apk\n"
                "package:/data/app/game/split_config.apk\n"
            ),
            shell_result(
                "package:com.pwrd.pwm installer=com.android.vending\n"
            ),
            shell_result(""),
        )
        error = adbutils.AdbError("device disconnected")

        def chunks(remote: str) -> Iterator[bytes]:
            """Copy the first file before simulating a device disconnect.

            Args:
                remote: Android source path.

            Yields:
                Simulated contents of the first file.

            Raises:
                adbutils.AdbError: When the next transfer starts.
            """
            if remote.endswith("/base.apk"):
                yield b"partial bundle"
                return
            raise error

        device.sync.iter_content.side_effect = chunks
        with patch("adbutils.AdbClient", return_value=client):
            result = self.run_download()
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("device disconnected", result.output)
        self.assertIn("adb devices -l", result.output)
        self.assertEqual(device.sync.iter_content.call_count, 2)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_uses_official_https_by_default_for_ru_and_cn(self):
        """Use a browser User-Agent only for the Tencent archive request."""
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("AndroidManifest.xml", b"fixture")
        ru_apk = "https://cdn.infiplay.com/pwm/build/pwm-v1.781.3-C1010.apk"
        cn_apk = "https://imtt2.dd.qq.com/sjy.00008/com.tencent.wmsj.apk"
        cn_app = {
            "pkg_name": "com.tencent.wmsj",
            "download_url": cn_apk.replace("https:", "http:"),
        }
        cn_data = {"components": [None, {"data": {"itemData": [cn_app]}}]}
        cn_payload = {
            "props": {"pageProps": {"dynamicCardResponse": {"data": cn_data}}}
        }
        cases = (
            (
                "ru",
                "https://pwm.infiplay.com/",
                f"<a href='{ru_apk}'>APK</a>" * 2,
                ru_apk,
                None,
            ),
            (
                "cn",
                "https://sj.qq.com/appdetail/com.tencent.wmsj",
                f"<script type='application/json' id='__NEXT_DATA__'>"
                f"{json.dumps(cn_payload)}</script>",
                cn_apk,
                "Mozilla/5.0",
            ),
        )
        for region, page_url, page, apk_url, user_agent in cases:
            with (
                self.subTest(region=region),
                patch("urllib.request.urlopen") as fetch,
            ):
                fetch.side_effect = [
                    http_response(page_url, page.encode()),
                    http_response(apk_url, buffer.getvalue()),
                ]
                files = ApkDownloader().download(region, self.root / region)
                page_request, archive_request = [
                    call.args[0] for call in fetch.call_args_list
                ]
                self.assertEqual(page_request, page_url)
                self.assertEqual(archive_request.full_url, apk_url)
                self.assertEqual(
                    archive_request.get_header("User-agent"), user_agent
                )
                self.assertEqual(files[0].read_bytes(), buffer.getvalue())

    def test_http_failure_leaves_no_output(self):
        """Fail the command when the publisher returns an HTTP error."""
        page_url = "https://pwm.infiplay.com/"
        error = HTTPError(page_url, 503, "Service Unavailable", {}, None)
        with patch("urllib.request.urlopen", side_effect=error) as fetch:
            result = self.run_download("--region", "ru")
            fetch.assert_called_once()
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_html_response_does_not_publish_an_apk(self):
        """Reject an HTTP success response containing HTML."""
        page_url = "https://pwm.infiplay.com/"
        apk_url = "https://cdn.infiplay.com/pwm/build/pwm.apk"
        page = f'<a href="{apk_url}">APK</a>'.encode()
        with patch("urllib.request.urlopen") as fetch:
            fetch.side_effect = [
                http_response(page_url, page),
                http_response(apk_url, b"<script>example</script>"),
            ]
            result = self.run_download("--region", "ru")
            self.assertEqual(fetch.call_count, 2)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Downloading pwm.apk", result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_bundle_is_preserved(self):
        """Fail before opening the network when files already exist."""
        self.destination.mkdir()
        existing = self.destination / "base.apk"
        existing.write_bytes(b"original")
        with patch("urllib.request.urlopen") as fetch:
            result = self.run_download("--region", "ru")
            fetch.assert_not_called()
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(existing.read_bytes(), b"original")

    def test_help_contains_adb_setup_in_the_main_description(self):
        """List setup before the options and omit manual source selection."""
        runner = CliRunner()
        result = runner.invoke(app, ["download", "apk", "--help"])
        self.assertEqual(result.exit_code, 0)
        self.assertRegex(
            result.output, r"Android\.[ \t]*\n[ \t]*\n[ \t]*Install"
        )
        self.assertLess(
            result.output.index("USB debugging"), result.output.index("Options")
        )
        self.assertIn("--adb", result.output)
        for option in ("--device", "--serial", "--version"):
            self.assertNotIn(option, result.output)
        self.assertEqual(runner.invoke(app, ["versions"]).exit_code, 2)

    def test_root_help_focuses_on_commands(self):
        """Show available commands and help in the root usage."""
        result = CliRunner().invoke(app, ["--help"])
        self.assertEqual(result.exit_code, 0)
        for label in ("download", "patch", "--help"):
            self.assertIn(label, result.output)
        for label in ("[OPTIONS]", "--install-completion", "--show-completion"):
            self.assertNotIn(label, result.output)
