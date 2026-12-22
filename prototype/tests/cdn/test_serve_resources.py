import http.client
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from listeners import running_listeners

from pwm.cdn.server import ResourceServer

HOST = "cdn.pwm.test"
UPDATE = "/1799/res_zs/res/Android/ASTC/UpdateResPackage/ResVersion.txt"
LIST = "/1799/conf/serverlist/Android_HW.txt"
WORLD_LIST = Path(__file__).resolve().parents[3] / "experiments/global-local-world-list.txt"
PUFFER = "/cn/PufResPackage/ResData/sub_ResData/common/fixture.data"
VIDEO = "/1799/res_zs/skilleffectpreview/sample.mp4"


class ResourceServerTest(unittest.TestCase):
    def setUp(self):
        """Serve temporary resource mounts over a local connection."""
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        fixtures = {
            "astc/UpdateResPackage/ResVersion.txt": b"3715\n",
            "pvr/UpdateResPackage/ResVersion.txt": b"3715\n",
            "ru/UpdateResPackage/ResVersion.txt": b"3561\n",
            "global/conf/serverlist/Android_HW.txt": b"publisher list",
            "global/res_zs/skilleffectpreview/sample.mp4": b"0123456789",
            "global/res_zs/res/Android/ASTC/UpdateResPackage/OnlyInParent.txt": b"wrong profile",
            "cn/PufResPackage/ResData/sub_ResData/common/fixture.data": b"cn-puffer",
            "cn/SubResPackage/Map/sample.poles": b"POLE",
            "empty.txt": b"",
        }
        for name, body in fixtures.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)

        mounts = (
            ("/1799", root / "global"),
            ("/1799/res_zs/res/Android/ASTC", root / "astc"),
            ("/1799/res_zs/res/Android/PVRETC", root / "pvr"),
            ("/1781/res_zs/res/Android/ASTC", root / "ru"),
            ("/cn", root / "cn"),
        )
        files = ((LIST, WORLD_LIST), ("/empty", root / "empty.txt"))
        self.server = ResourceServer(("127.0.0.1", 0), HOST, mounts, files)
        self.addCleanup(self.server.server_close)
        self.enterContext(running_listeners(self.server))
        self.connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        self.addCleanup(self.connection.close)

    def request(self, method, path, *, headers=None, host=HOST):
        self.connection.request(method, path, headers={"Host": host, **(headers or {})})
        with self.connection.getresponse() as response:
            return response.status, response.headers, response.read()

    def test_notice_changes_do_not_affect_resource_caching(self):
        """Switch between active and empty notices on one connection without leaking headers."""
        from pwm.config.models import NoticeSettings

        url = "/1799/res_zs/notice_EN/Android_Notice/Android_Notice.txt"
        empty = NoticeSettings(mode="no-content")
        active = NoticeSettings(mode="localized", translations={"EN": {"title": "Event", "body": "Hello"}})
        for notice in (empty, active, empty, active):
            self.server.notice = notice
            status, headers, body = self.request("GET", url)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(status, 204 if notice is empty else 200)
            self.assertEqual(b"Hello" in body, notice is active)
            self.assertNotIn("Cache-Control", self.request("GET", UPDATE)[1])

    def test_notice_log_distinguishes_empty_content_and_missing_files(self):
        """Compare three responses on one connection without logging notice text or query strings."""
        url = "/1799/res_zs/notice_EN/Android_Notice/Android_Notice.txt"
        path = self.server.mounts[("1799",)] / url.removeprefix("/1799/")
        path.parent.mkdir(parents=True)
        with patch("pwm.cdn.server.record") as events:
            for content in (b"sample", b"", None):
                if content is None:
                    path.unlink()
                else:
                    path.write_bytes(content)
                status, headers, body = self.request("GET", url + "?v=private")
                expected = dict(method="GET", path=url, status=404 if content is None else 200)
                self.assertEqual(status, expected["status"])
                self.assertEqual(headers["Cache-Control"], "no-store")
                if content is not None:
                    self.assertEqual(body, content)
                    self.assertEqual(headers["Content-Type"], "text/plain")
                    expected.update(content_length=len(content), content_type="text/plain")
                events.assert_called_once_with("cdn_http", **expected)
                events.reset_mock()

    def test_reads_all_mounted_profiles_and_uses_local_world_list(self):
        for url, expected in (
            (UPDATE, b"3715\n"),
            (UPDATE.replace("ASTC", "PVRETC"), b"3715\n"),
            (UPDATE.replace("1799", "1781"), b"3561\n"),
            (LIST, WORLD_LIST.read_bytes()),
            (PUFFER + "?rev=1", b"cn-puffer"),
            ("/cn/SubResPackage/Map/sample.poles", b"POLE"),
            ("/empty", b""),
        ):
            with self.subTest(url=url):
                status, headers, body = self.request("GET", url)
                self.assertEqual((status, body), (200, expected))
                self.assertEqual(int(headers["Content-Length"]), len(expected))

    def test_world_status_updates_only_the_selected_world_without_writing_the_file(self):
        """Refresh only the status field on each request and preserve byte ranges."""
        original = WORLD_LIST.read_bytes()
        self.assertIn(b"3345\t0\t0", original)
        for value in (0, 1, 2, 3):
            self.server.world_status = (9999, value)
            expected = original.replace(b"3345\t0\t0", f"3345\t{value}\t0".encode())
            self.assertEqual(self.request("GET", LIST)[2], expected)
            offset = expected.index(b"3345") + 5
            status, _, data = self.request("GET", LIST, headers={"Range": f"bytes={offset}-{offset}"})
            self.assertEqual((status, data), (206, str(value).encode()))
        self.server.world_status = (777, 1)
        self.assertEqual(self.request("GET", LIST)[2], original)
        self.assertEqual(WORLD_LIST.read_bytes(), original)

    def test_world_list_is_not_cached_across_status_changes(self):
        """Keep list status fresh across retries without changing cache policy for other files."""
        for code in (None, 1, 0):
            self.server.world_status = None if code is None else (9999, code)
            for method, headers, expected in (
                ("GET", {}, 200),
                ("HEAD", {}, 200),
                ("GET", {"Range": "bytes=0-5"}, 206),
            ):
                with self.subTest(status=code, method=method, headers=headers):
                    status, response, _ = self.request(method, LIST + "?retry=1", headers=headers)
                    self.assertEqual(status, expected)
                    self.assertEqual(response.get("Cache-Control"), "no-store")
            self.assertNotIn("Cache-Control", self.request("GET", UPDATE)[1])

    def test_local_world_list_exposes_all_global_languages(self):
        status, _, body = self.request("GET", LIST)
        self.assertEqual(status, 200)
        section = ""
        languages = []
        for line in body.decode("utf-8-sig").splitlines():
            if line.startswith("["):
                section = line
            elif (
                line
                and not line.startswith("#")
                and section
                in (
                    "[openlanguage]",
                    "[defaultlanguage]",
                    "[languageconfig]",
                )
            ):
                languages.append((section, *line.split("\t")))
        self.assertEqual(
            languages,
            [
                ("[openlanguage]", "1"),
                ("[defaultlanguage]", "EN", "167102", "167111"),
                ("[languageconfig]", "CN", "167101", "167110"),
                ("[languageconfig]", "GER", "167106", "167113"),
                ("[languageconfig]", "FR", "167108", "167115"),
                ("[languageconfig]", "ES", "167109", "167116"),
                ("[languageconfig]", "PT", "167107", "167114"),
                ("[languageconfig]", "KR", "167118", "167119"),
            ],
        )

    def test_head_reports_full_size_and_get_uses_byte_ranges(self):
        status, headers, body = self.request("HEAD", VIDEO, headers={"Range": "bytes=3-5"})
        self.assertEqual((status, body, headers["Content-Length"]), (200, b"", "10"))
        self.assertEqual(headers["Content-Type"], "video/mp4")
        for requested, returned, expected in (
            ("3-5", "3-5", b"345"),
            ("8-", "8-9", b"89"),
            ("-2", "8-9", b"89"),
            ("8-15", "8-9", b"89"),
        ):
            with self.subTest(requested=requested):
                status, headers, body = self.request("GET", VIDEO, headers={"Range": f"bytes={requested}"})
                self.assertEqual((status, body), (206, expected))
                self.assertEqual(headers["Content-Range"], f"bytes {returned}/10")
                self.assertEqual(int(headers["Content-Length"]), len(expected))
        status, headers, body = self.request("GET", VIDEO, headers={"Range": "bytes=10-"})
        self.assertEqual((status, body, headers["Content-Range"]), (416, b"", "bytes */10"))

    def test_if_range_with_unavailable_validator_returns_the_complete_file(self):
        """Restart a download when its cached validator cannot be matched."""
        for requested, validator in (
            ("8-", '"previous-revision"'),
            ("8-", "Thu, 01 Jan 2026 00:00:00 GMT"),
            ("10-", '"previous-revision"'),
        ):
            with self.subTest(requested=requested, validator=validator):
                status, headers, body = self.request(
                    "GET",
                    VIDEO,
                    headers={"Range": f"bytes={requested}", "If-Range": validator},
                )
                self.assertEqual((status, body), (200, b"0123456789"))
                self.assertEqual(headers["Content-Length"], "10")
                self.assertNotIn("Content-Range", headers)

    def test_missing_files_do_not_fall_back_to_other_profiles(self):
        for url in (
            UPDATE.replace("ResVersion.txt", "OnlyInParent.txt"),
            UPDATE.replace("ASTC", "NOT_A_PROFILE"),
            "/cn/",
            "/cn/PufResPackage/%2e%2e/local-worlds.txt",
        ):
            with self.subTest(url=url):
                self.assertEqual(self.request("GET", url)[0], 404)
        self.assertEqual(self.request("GET", UPDATE, host="other.test")[0], 421)


if __name__ == "__main__":
    unittest.main()
