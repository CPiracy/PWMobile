"""Copy original APK and OBB files from an Android device."""

from contextlib import closing
from pathlib import Path, PurePosixPath, PureWindowsPath

import adbutils

from .apk_download_error import ApkDownloadError
from .file_transfer import FileTransfer
from .region import PACKAGES


class AdbApkDownloader:
    """Copy the installed APK files and OBB expansion files from Android."""

    def __init__(self, transfer: FileTransfer | None = None) -> None:
        """Prepare a client for the local ADB service.

        Use the same executable lookup as the ADB client so a stale shell
        PATH does not conceal the packaged ADB executable.

        Args:
            transfer: Optional file writer with CLI progress reporting.

        Raises:
            ApkDownloadError: If the ADB client finds no executable.
        """
        try:
            adbutils.adb_path()
        except adbutils.AdbError as error:
            raise ApkDownloadError(
                "ADB executable was not found. Install it for your system.\n\n"
                "Windows (WinGet)\n"
                "  winget install --id Google.PlatformTools --exact\n"
                "Ubuntu / Debian\n"
                "  sudo apt install adb\n"
                "macOS (Homebrew)\n"
                "  brew install --cask android-platform-tools\n\n"
                "On Windows, reopen PowerShell after installation and "
                "check adb version."
            ) from error
        self._client = adbutils.AdbClient(socket_timeout=10)
        self._transfer = transfer or FileTransfer()

    def download(self, region: str, destination: Path) -> None:
        """Copy the installed APK and available OBB files.

        Package-manager paths include every split APK. Check basenames before
        transfer so different Android paths cannot overwrite one local file.

        Args:
            region: Distribution region, one of global, ru, or cn.
            destination: Existing staging directory for the files.

        Raises:
            ApkDownloadError: If the device, package, or files are unavailable
                or the ADB connection fails.
            OSError: If a file cannot be written to the staging directory.
        """
        package, store = PACKAGES[region]
        device = self._select_device()
        try:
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
            sync = device.sync
            for remote in files:
                source = remote.as_posix()
                size = sync.stat(source).size or None
                with closing(sync.iter_content(source)) as chunks:
                    written = self._transfer.write(
                        destination / remote.name, chunks, size
                    )
                if not written:
                    raise ApkDownloadError(
                        f"ADB produced an empty file for {remote.name}."
                    )
        except (adbutils.AdbError, ConnectionError, TimeoutError) as error:
            raise ApkDownloadError(
                f"ADB could not copy the APK bundle. {error}\n"
                "Check the connection with adb devices -l and rerun."
            ) from error

    def _select_device(self) -> adbutils.AdbDevice:
        """Select the sole device ready to copy files.

        Ask ADB for all device states so the CLI can distinguish a phone that
        needs authorization from a missing phone or an ambiguous selection.

        Returns:
            The single connected, authorized Android device.

        Raises:
            ApkDownloadError: If the ADB server is unreachable or there is
                no single ready device.
        """
        try:
            devices = self._client.list()
        except (adbutils.AdbError, OSError) as error:
            raise ApkDownloadError(
                "Could not reach the ADB server. Run adb start-server, then "
                "check adb devices -l and rerun."
            ) from error

        ready = [device for device in devices if device.state == "device"]
        if len(ready) == 1:
            return self._client.device(serial=ready[0].serial)
        if len(ready) > 1:
            raise ApkDownloadError(
                "Multiple Android devices are ready via ADB. Disconnect the "
                "extra devices or stop their emulators, then rerun."
            )

        states = {device.state for device in devices}
        if "unauthorized" in states:
            raise ApkDownloadError(
                "ADB has no authorized device. Unlock the phone and accept "
                "the USB debugging prompt, then rerun."
            )
        if "offline" in states:
            raise ApkDownloadError(
                "The Android device is offline. Reconnect the device and "
                "check adb devices -l."
            )
        raise ApkDownloadError(
            "No Android device available via ADB. Connect the phone with "
            "USB debugging enabled and check adb devices -l.\n"
            "For USB, run the downloader on the host OS outside WSL or a "
            "virtual machine."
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
