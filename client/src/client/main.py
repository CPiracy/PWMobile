"""Expose the CLI for preparing Perfect World Mobile clients."""

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from .download.apk_download_error import ApkDownloadError
from .download.apk_downloader import ApkDownloader
from .download.region import Region

RegionOption = Annotated[
    Region,
    typer.Option(case_sensitive=False, help="Region of the original release."),
]

app = typer.Typer(
    help="Prepare Perfect World Mobile client builds.",
    add_completion=False,
    no_args_is_help=True,
    options_metavar="",
)
download_app = typer.Typer(
    help="Obtain original client files.", no_args_is_help=True
)
patch_app = typer.Typer(
    help="Preview changes to original files.", no_args_is_help=True
)
app.add_typer(download_app, name="download")
app.add_typer(patch_app, name="patch")


@contextmanager
def _show_file_progress(
    filename: str, size: int | None
) -> Iterator[Callable[[int], None] | None]:
    """Show download activity on standard error.

    Report the filename even when the source has no length. Keeping progress
    on standard error leaves standard output available for the bundle paths.

    Args:
        filename: Original filename to display.
        size: Total expected bytes when known.

    Yields:
        The byte progress updater when the source reports a size.
    """
    label = f"Downloading {filename}"
    if not size:
        typer.echo(label, err=True)
        yield None
        return
    with typer.progressbar(length=size, label=label, file=sys.stderr) as bar:
        yield bar.update


@download_app.command(
    "apk",
    help=(
        "Download an original APK or copy it from Android.\n\n"
        "Install Android SDK Platform-Tools if ADB is unavailable. On the "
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
) -> None:
    """Obtain the original APK bundle for the chosen region.

    The CLI supplies the destination and source choice. The downloader
    handles the transfer and returns paths for the CLI to display.

    Args:
        destination: New or empty directory for the APK and OBB files.
        region: Region used to choose the distribution channel.
        use_adb: Copy from an Android device.

    Raises:
        typer.Exit: If a download fails with actionable source guidance.
        OSError: If a publisher request or file operation fails.
        zipfile.BadZipFile: If the publisher sends an invalid APK archive.
    """
    typer.echo("Preparing APK download...", err=True)
    try:
        files = ApkDownloader(_show_file_progress).download(
            region.value, destination, use_adb=use_adb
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
