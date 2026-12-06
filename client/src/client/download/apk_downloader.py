"""Select the APK source and publish the completed bundle."""

import shutil
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryDirectory
from urllib import request
from urllib.parse import urlsplit

from .adb_apk_downloader import AdbApkDownloader
from .apk_download_error import ApkDownloadError
from .infiplay_apk_source import InfiplayApkSource
from .tencent_apk_source import TencentApkSource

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
