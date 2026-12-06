"""Copy original APK and OBB files from an Android device."""

import shutil
from pathlib import Path, PurePosixPath, PureWindowsPath

import adbutils

from .apk_download_error import ApkDownloadError
from .region import PACKAGES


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
        package, store = PACKAGES[region]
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
