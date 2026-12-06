"""Exercise APK downloads with publisher and ADB fixtures."""

import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from zipfile import ZipFile

import adbutils
from typer.testing import CliRunner

from client.apk_download import ApkDownloader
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
    device = client.device.return_value
    device.shell2.side_effect = responses
    device.sync.pull_file.side_effect = lambda remote, output: (
        output.write_text(remote)
    )
    return client, device


class HttpResponse(BytesIO):
    """Provide HTTPS response bytes and the final URL for archive tests."""

    def __init__(self, url: str, content: bytes) -> None:
        """Create a buffered response for a fixture URL.

        Args:
            url: Final response URL.
            content: Bytes the response should return.
        """
        super().__init__(content)
        self.url = url

    def geturl(self) -> str:
        """Return the response URL used by the scheme check."""
        return self.url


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

    @patch("client.apk_download.shutil.which", return_value=None)
    def test_missing_adb_is_a_short_cli_error(self, _which):
        """Show the missing local prerequisite without opening a device."""
        result = self.run_download()
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("ADB was not found", result.output)
        self.assertFalse(self.destination.exists())

    @patch("client.apk_download.shutil.which", return_value="adb")
    def test_device_selection_failure_leaves_no_output(self, _which):
        """Stop the operation if ADB cannot select a device."""
        for message in (
            "Can't find any android device/emulator",
            "more than one device/emulator, please specify the serial number",
        ):
            with self.subTest(message=message):
                with patch("client.apk_download.adbutils.AdbClient") as factory:
                    factory.return_value.device.side_effect = adbutils.AdbError(
                        message
                    )
                    result = self.run_download()
                    factory.return_value.device.assert_called_once_with(
                        serial=None
                    )
                self.assertNotEqual(result.exit_code, 0)
                self.assertFalse(self.destination.exists())

    @patch("client.apk_download.shutil.which", return_value="adb")
    def test_missing_app_or_wrong_global_store_fails_before_copy(self, _which):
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
                    "client.apk_download.adbutils.AdbClient",
                    return_value=client,
                ):
                    result = self.run_download()
                self.assertNotEqual(result.exit_code, 0)
                self.assertIn(expected, result.output)
                device.sync.pull_file.assert_not_called()
                self.assertFalse(self.destination.exists())

    @patch("client.apk_download.shutil.which", return_value="adb")
    def test_collects_all_apks_and_obb_files(self, _which):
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
        with patch(
            "client.apk_download.adbutils.AdbClient", return_value=client
        ):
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
        self.assertEqual(device.sync.pull_file.call_count, 4)
        self.assertEqual(
            (self.destination / "base.apk").read_text(),
            "/data/app/game/base.apk",
        )

    @patch("client.apk_download.shutil.which", return_value="adb")
    def test_device_option_uses_adb_for_cn_and_allows_missing_obb_directory(
        self, _which
    ):
        """Allow copying CN from a selected device when OBB is absent."""
        client, _ = connected_phone(
            shell_result("package:/data/app/game/base.apk\n"),
            shell_result("ls: No such file or directory", returncode=1),
        )
        options = [
            "download",
            "apk",
            str(self.destination),
            "--region",
            "cn",
            "--device",
            "phone",
        ]
        with patch(
            "client.apk_download.adbutils.AdbClient", return_value=client
        ):
            result = CliRunner().invoke(app, options)
        self.assertEqual(result.exit_code, 0, result.output)
        client.device.assert_called_once_with(serial="phone")
        self.assertEqual(
            [file.name for file in self.destination.iterdir()], ["base.apk"]
        )

    @patch("client.apk_download.shutil.which", return_value="adb")
    def test_failed_pull_leaves_no_partial_bundle(self, _which):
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

        def pull(remote: str, output: Path) -> int:
            """Copy the first file before simulating a device disconnect.

            Args:
                remote: Android source path.
                output: Local staging file.

            Returns:
                Number of bytes written for the first file.

            Raises:
                adbutils.AdbError: When the next transfer starts.
            """
            if remote.endswith("/base.apk"):
                return output.write_bytes(b"partial bundle")
            raise error

        device.sync.pull_file.side_effect = pull
        with patch(
            "client.apk_download.adbutils.AdbClient", return_value=client
        ):
            result = self.run_download()
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(device.sync.pull_file.call_count, 2)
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
                patch("client.apk_download.request.urlopen") as fetch,
            ):
                fetch.side_effect = [
                    HttpResponse(page_url, page.encode()),
                    HttpResponse(apk_url, buffer.getvalue()),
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
        with patch(
            "client.apk_download.request.urlopen", side_effect=error
        ) as fetch:
            result = self.run_download("--region", "ru")
            fetch.assert_called_once()
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_html_response_does_not_publish_an_apk(self):
        """Reject an HTTP success response containing HTML."""
        page_url = "https://pwm.infiplay.com/"
        apk_url = "https://cdn.infiplay.com/pwm/build/pwm.apk"
        page = f'<a href="{apk_url}">APK</a>'.encode()
        with patch("client.apk_download.request.urlopen") as fetch:
            fetch.side_effect = [
                HttpResponse(page_url, page),
                HttpResponse(apk_url, b"<script>example</script>"),
            ]
            result = self.run_download("--region", "ru")
            self.assertEqual(fetch.call_count, 2)
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_bundle_is_preserved(self):
        """Fail before opening the network when files already exist."""
        self.destination.mkdir()
        existing = self.destination / "base.apk"
        existing.write_bytes(b"original")
        with patch("client.apk_download.request.urlopen") as fetch:
            result = self.run_download("--region", "ru")
            fetch.assert_not_called()
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(existing.read_bytes(), b"original")

    def test_help_contains_adb_setup_and_omits_version_selection(self):
        """Keep setup instructions in the APK command help."""
        runner = CliRunner()
        result = runner.invoke(app, ["download", "apk", "--help"])
        self.assertEqual(result.exit_code, 0)
        self.assertIn("USB debugging", result.output)
        self.assertIn("--adb", result.output)
        self.assertNotIn("--version", result.output)
        self.assertEqual(runner.invoke(app, ["versions"]).exit_code, 2)
