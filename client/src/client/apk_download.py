"""Download original client packages from a publisher or Android device."""

import json
import shutil
import zipfile
from abc import ABC, abstractmethod
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryDirectory
from urllib import request
from urllib.parse import urlsplit, urlunsplit

import adbutils

_PACKAGES = {
    "global": ("com.pwrd.pwm", "Google Play"),
    "ru": ("com.pwrd.pwmru", "INFIPLAY"),
    "cn": ("com.tencent.wmsj", "Tencent MyApp"),
}
_TENCENT_PAGE = f"https://sj.qq.com/appdetail/{_PACKAGES['cn'][0]}"
_INFIPLAY_PAGE = "https://pwm.infiplay.com/"
_INFIPLAY_DOWNLOADS = "https://cdn.infiplay.com/pwm/build/"


class ApkDownloadError(Exception):
    """Report a missing prerequisite or unexpected publisher response."""


class _PublisherPage(HTMLParser):
    """Read APK links and structured storefront data from publisher HTML."""

    def __init__(self, content: str) -> None:
        """Collect the information needed to resolve a publisher link.

        Both stores return HTML. Collect anchor attributes and the embedded
        Tencent JSON using the same standard HTML parser.

        Args:
            content: Complete HTML document from the publisher.
        """
        super().__init__()
        self.links: list[str] = []
        self.metadata = ""
        self._in_metadata = False
        self.feed(content)
        self.close()

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        """Record links and recognize the Tencent metadata element.

        Args:
            tag: Parsed HTML tag name.
            attrs: Decoded HTML attributes supplied by the parser.
        """
        attributes = dict(attrs)
        if tag == "a" and (link := attributes.get("href")):
            self.links.append(link)
        if tag == "script":
            self._in_metadata = attributes.get("id") == "__NEXT_DATA__"

    def handle_data(self, data: str) -> None:
        """Collect text while reading the publisher's JSON script.

        Args:
            data: Text supplied by the parser.
        """
        if self._in_metadata:
            self.metadata += data

    def handle_endtag(self, tag: str) -> None:
        """End metadata collection when the script closes.

        Args:
            tag: Parsed HTML tag name.
        """
        if tag == "script":
            self._in_metadata = False


class AdbApkDownloader:
    """Copy the installed APK files and OBB expansion files from Android."""

    def __init__(self) -> None:
        """Prepare a client for the local ADB service.

        The standard ADB service handles USB discovery and device
        authorization. Its executable must be available on PATH.

        Raises:
            ApkDownloadError: If adb is missing from PATH.
        """
        if shutil.which("adb") is None:
            raise ApkDownloadError("ADB was not found on PATH.")
        self._client = adbutils.AdbClient(socket_timeout=10)

    def download(
        self, region: str, destination: Path, serial: str | None = None
    ) -> None:
        """Copy the installed APK and available OBB files.

        Package-manager paths include every split APK. Check basenames before
        transfer so different Android paths cannot overwrite one local file.

        Args:
            region: Distribution region, one of global, ru, or cn.
            destination: Existing staging directory for the files.
            serial: Optional serial of the Android device to use.

        Raises:
            ApkDownloadError: If the package is missing or its file list
                cannot be used for a complete transfer.
            adbutils.AdbError: If ADB cannot select a device or read a file.
            OSError: If a file cannot be written to the staging directory.
        """
        package, store = _PACKAGES[region]
        device = self._client.device(serial=serial)
        files = self._apk_paths(device, package, store) + self._obb_paths(
            device, package
        )
        names = [path.name for path in files]
        if any(not self._is_basename(name) for name in names) or len(
            {name.casefold() for name in names}
        ) != len(names):
            raise ApkDownloadError(
                "ADB returned invalid or duplicate artifact names."
            )
        for remote in files:
            if not device.sync.pull_file(
                remote.as_posix(), destination / remote.name
            ):
                raise ApkDownloadError(
                    f"ADB produced an empty file for {remote.name}."
                )

    @staticmethod
    def _apk_paths(
        device: adbutils.AdbDevice, package: str, store: str
    ) -> list[PurePosixPath]:
        """Get installed APK paths from the Android package manager.

        The Global package name is shared by more than one store. Read its
        recorded installer to ensure this path selects the Google Play copy.

        Args:
            device: Connected Android device.
            package: Expected Android package name.
            store: Distribution channel used in the installation instructions.

        Returns:
            Absolute Android paths to the base APK and any split APKs.

        Raises:
            ApkDownloadError: If the package is missing, its paths are
                invalid, or the Global APK came from a different installer.
            adbutils.AdbError: If the package manager cannot be reached.
        """
        result = device.shell2(["pm", "path", package], timeout=10)
        paths = [
            PurePosixPath(line.removeprefix("package:"))
            for line in result.output.splitlines()
            if line.startswith("package:")
        ]
        if not paths:
            raise ApkDownloadError(
                f"{package} is not installed. Install from {store} and rerun."
            )
        if result.returncode or any(
            not path.is_absolute() or path.suffix != ".apk" for path in paths
        ):
            raise ApkDownloadError(
                f"ADB could not locate the installed APK files for {package}."
            )

        if store == "Google Play":
            installed = device.shell2(
                ["pm", "list", "packages", "-i", package], timeout=10
            )
            entries = (line.split() for line in installed.output.splitlines())
            if installed.returncode or not any(
                entry[:1] == [f"package:{package}"]
                and "installer=com.android.vending" in entry[1:]
                for entry in entries
            ):
                raise ApkDownloadError(
                    f"Install {package} from Google Play and rerun."
                )
        return paths

    def _obb_paths(
        self, device: adbutils.AdbDevice, package: str
    ) -> list[PurePosixPath]:
        """Find OBB expansion files belonging to the selected package.

        Expansion files are optional because some stores install all of the
        necessary files as APKs.

        Args:
            device: Connected Android device.
            package: Android package name used for the expansion directory.

        Returns:
            Absolute Android paths to the available OBB files.

        Raises:
            ApkDownloadError: If Android cannot list an existing OBB directory.
            adbutils.AdbError: If the device connection fails.
        """
        directory = PurePosixPath("/sdcard/Android/obb") / package
        result = device.shell2(["ls", "-1", directory.as_posix()], timeout=10)
        if result.returncode:
            if "no such file or directory" in result.output.lower():
                return []
            raise ApkDownloadError(
                f"ADB could not list OBB files: {result.output.strip()}"
            )
        return [
            directory / line
            for line in result.output.splitlines()
            if line.endswith(".obb") and self._is_basename(line)
        ]

    @staticmethod
    def _is_basename(name: str) -> bool:
        """Check that an artifact name fits directly in the output directory.

        Apply both path conventions because Android filenames are copied to
        either Windows or POSIX hosts.

        Args:
            name: Filename from the device or publisher URL.

        Returns:
            True if the name can be used without creating a nested path or
            addressing a Windows alternate data stream.
        """
        return (
            name not in {"", ".", ".."}
            and PurePosixPath(name).name == PureWindowsPath(name).name == name
            and ":" not in name
        )


class PublisherApkSource(ABC):
    """Prepare an archive request from a public publisher storefront.

    Storefronts share the same HTML fetch. Each source reads its own
    published metadata and supplies any archive-specific headers.

    Attributes:
        page_url: Public storefront URL.
        store: Publisher name shown in errors.
    """

    page_url: str
    store: str

    def apk_request(self) -> request.Request:
        """Get the request for the APK currently advertised by the store.

        Publishers replace download URLs independently of the tool. Resolve
        the link from the current storefront on every download.

        Returns:
            HTTPS request containing the publisher's required headers.

        Raises:
            ApkDownloadError: If the page does not identify a usable link.
            urllib.error.URLError: If the storefront request fails.
            json.JSONDecodeError: If embedded storefront JSON is invalid.
            KeyError: If required storefront metadata is missing.
            IndexError: If the expected storefront item is missing.
        """
        with request.urlopen(self.page_url, timeout=15) as response:
            page = _PublisherPage(response.read().decode("utf-8-sig"))
        source = self._request_from(page)
        if source is None:
            raise ApkDownloadError(
                f"Could not find an official {self.store} APK link. Try --adb."
            )
        return source

    @abstractmethod
    def _request_from(self, page: _PublisherPage) -> request.Request | None:
        """Read the archive request from a parsed publisher page.

        Args:
            page: Parsed storefront HTML and embedded metadata.

        Returns:
            The APK request if the publisher identifies a usable link.
        """


class InfiplayApkSource(PublisherApkSource):
    """Read the unambiguous APK link published by INFIPLAY."""

    page_url = _INFIPLAY_PAGE
    store = _PACKAGES["ru"][1]

    def _request_from(self, page: _PublisherPage) -> request.Request | None:
        """Select the APK URL from INFIPLAY's download anchors.

        The publisher repeats the same link throughout the page. Count
        distinct archive URLs to verify that the release is unambiguous.

        Args:
            page: Parsed INFIPLAY storefront.

        Returns:
            A request for the unique publisher archive link, if present.
        """
        links = {
            link
            for link in page.links
            if link.startswith(_INFIPLAY_DOWNLOADS)
            and urlsplit(link).path.endswith(".apk")
        }
        return request.Request(links.pop()) if len(links) == 1 else None


class TencentApkSource(PublisherApkSource):
    """Read the APK link and request options published by Tencent MyApp."""

    page_url = _TENCENT_PAGE
    store = _PACKAGES["cn"][1]

    def _request_from(self, page: _PublisherPage) -> request.Request | None:
        """Read the current package link from Tencent's embedded JSON.

        The archive host returns HTML to the default HTTP client. A browser
        User-Agent yields the APK on the corresponding HTTPS URL.

        Args:
            page: Parsed Tencent storefront.

        Returns:
            HTTPS archive request for the expected package, if present.

        Raises:
            json.JSONDecodeError: If the embedded metadata is invalid JSON.
            KeyError: If a required metadata field is missing.
            IndexError: If the expected storefront item is missing.
        """
        if not page.metadata:
            return None
        response = json.loads(page.metadata)["props"]["pageProps"][
            "dynamicCardResponse"
        ]
        app = response["data"]["components"][1]["data"]["itemData"][0]
        source = urlsplit(app["download_url"])
        if (
            app["pkg_name"] == _PACKAGES["cn"][0]
            and source.scheme in {"http", "https"}
            and source.netloc in {"imtt.dd.qq.com", "imtt2.dd.qq.com"}
            and source.path.endswith(".apk")
        ):
            url = urlunsplit(
                ("https", source.netloc, source.path, source.query, "")
            )
            return request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        return None


_PUBLISHER_SOURCES = {"ru": InfiplayApkSource, "cn": TencentApkSource}


class ApkDownloader:
    """Select the source and publish the completed APK bundle."""

    def download(
        self,
        region: str,
        destination: Path,
        *,
        use_adb: bool = False,
        serial: str | None = None,
    ) -> tuple[Path, ...]:
        """Download the selected region's original APK bundle.

        Stage files beside the destination so the final rename publishes the
        entire bundle at once. A failed transfer leaves the output untouched.
        Check for existing files before starting a large transfer.

        Args:
            region: Distribution region, one of global, ru, or cn.
            destination: New or empty directory for the completed bundle.
            use_adb: Select the connected device as the source.
            serial: Optional ADB serial. Supplying it selects the ADB source.

        Returns:
            Paths of the published files, sorted by filename.

        Raises:
            ApkDownloadError: If the source prerequisites or metadata fail.
            adbutils.AdbError: If device selection or transfer fails.
            FileExistsError: If the output directory already contains files.
            OSError: If a file or directory cannot be accessed.
            urllib.error.URLError: If the network request fails.
            zipfile.BadZipFile: If the download is not a readable ZIP archive.
            KeyError: If the archive lacks the Android manifest.
        """
        phone = (
            AdbApkDownloader()
            if use_adb or serial is not None or region == "global"
            else None
        )
        destination = destination.resolve()
        if destination.exists() and any(destination.iterdir()):
            raise FileExistsError(
                f"Choose a new or empty destination directory: {destination}"
            )

        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".apk-", dir=destination.parent) as temp:
            staging = Path(temp) / "files"
            staging.mkdir()
            if phone is None:
                self._download_apk(
                    _PUBLISHER_SOURCES[region]().apk_request(), staging
                )
            else:
                phone.download(region, staging, serial)
            names = sorted(file.name for file in staging.iterdir())
            if destination.exists():
                destination.rmdir()
            staging.rename(destination)
        return tuple(destination / name for name in names)

    @staticmethod
    def _download_apk(source: request.Request, directory: Path) -> None:
        """Stream a prepared APK request into the staging directory.

        The request carries any publisher-specific headers. Streaming keeps
        large archives out of memory. Opening the ZIP catches incomplete
        transfers and HTTP success responses that contain other content.

        Args:
            source: Prepared HTTPS request for the APK.
            directory: Existing staging directory for the archive.

        Raises:
            ApkDownloadError: If the filename is unsafe or the server
                redirects the download away from HTTPS.
            urllib.error.URLError: If the network request fails.
            OSError: If the archive cannot be written or read.
            zipfile.BadZipFile: If the response is not a readable ZIP.
            KeyError: If the archive lacks the Android manifest.
        """
        filename = PurePosixPath(urlsplit(source.full_url).path).name
        if PureWindowsPath(filename).name != filename or ":" in filename:
            raise ApkDownloadError(f"Invalid APK filename: {filename}")
        output = directory / filename
        with request.urlopen(source, timeout=30) as response:
            if urlsplit(response.geturl()).scheme != "https":
                raise ApkDownloadError(
                    "The publisher redirected the download away from HTTPS."
                )
            with output.open("xb") as file:
                shutil.copyfileobj(response, file, length=1024 * 1024)
        with zipfile.ZipFile(output) as apk:
            apk.getinfo("AndroidManifest.xml")
