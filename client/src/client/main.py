"""Expose the CLI for preparing Perfect World Mobile clients."""

from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from .apk_download import ApkDownloader, ApkDownloadError


class Region(StrEnum):
    """Identify the client distribution channel."""

    GLOBAL = "global"
    RU = "ru"
    CN = "cn"


RegionOption = Annotated[
    Region,
    typer.Option(case_sensitive=False, help="Region of the original release."),
]

app = typer.Typer(
    help="Prepare Perfect World Mobile client builds.", no_args_is_help=True
)
download_app = typer.Typer(
    help="Obtain original client files.", no_args_is_help=True
)
patch_app = typer.Typer(
    help="Preview changes to original files.", no_args_is_help=True
)
app.add_typer(download_app, name="download")
app.add_typer(patch_app, name="patch")


@download_app.command(
    "apk",
    help="Download an original APK or copy it from Android.",
    epilog=(
        "Install Android SDK Platform-Tools and add adb to PATH. On the "
        "phone, open Settings and About phone, then tap Build number seven "
        "times. In Developer options, enable USB debugging. Connect the "
        "phone, approve the computer and install the app from its store."
    ),
)
def download_apk(
    destination: Annotated[
        Path,
        typer.Argument(
            help="New or empty directory for the original APK and OBB files."
        ),
    ],
    region: RegionOption = Region.GLOBAL,
    use_adb: Annotated[
        bool, typer.Option("--adb", help="Copy from Android using ADB.")
    ] = False,
    device: Annotated[
        str | None,
        typer.Option(help="ADB device serial. Selects the ADB source."),
    ] = None,
) -> None:
    """Obtain the original APK bundle for the chosen region.

    The CLI supplies the destination and source choice. The downloader
    handles the transfer and returns paths for the CLI to display.

    Args:
        destination: New or empty directory for the APK and OBB files.
        region: Region used to choose the distribution channel.
        use_adb: Copy from an Android device.
        device: Optional serial of the Android device to use.

    Raises:
        typer.Exit: If a download prerequisite is missing.
        adbutils.AdbError: If ADB fails to select or read a device.
        OSError: If a publisher request or file operation fails.
        zipfile.BadZipFile: If the publisher sends an invalid APK archive.
    """
    try:
        files = ApkDownloader().download(
            region.value, destination, use_adb=use_adb, serial=device
        )
    except ApkDownloadError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    for path in files:
        typer.echo(path)


@download_app.command("cdn", help="Preview a CDN resource download.")
def download_cdn(
    destination: Annotated[
        Path, typer.Argument(help="Directory for original CDN resources.")
    ],
    region: RegionOption = Region.GLOBAL,
) -> None:
    """Show the requested CDN download without transferring files.

    Keep the region and destination visible while the CDN source is being
    implemented.

    Args:
        destination: Directory intended for the original CDN resources.
        region: Distribution region to use for the resource catalog.
    """
    typer.echo(f"Preview download CDN ({region.value}) to {destination}")


@patch_app.command("apk")
def patch_apk(
    source: Annotated[Path, typer.Argument(help="Original APK file.")],
    output: Annotated[Path, typer.Argument(help="Path for the patched APK.")],
) -> None:
    """Select an original APK and an output for the patched APK."""
    typer.echo(f"Preview patch APK {source} to {output}")


@patch_app.command("cdn")
def patch_cdn(
    source: Annotated[
        Path, typer.Argument(help="Original CDN resource directory.")
    ],
    output: Annotated[
        Path, typer.Argument(help="Directory for the patched CDN resources.")
    ],
    add_locale: Annotated[str, typer.Option(help="Locale to add, such as ru.")],
) -> None:
    """Select a CDN directory and an additional locale."""
    typer.echo(
        f"Preview patch CDN {source} to {output} and add locale {add_locale}"
    )
