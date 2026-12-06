from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer


class Region(StrEnum):
    GLOBAL = "global"
    RU = "ru"
    CN = "cn"


RegionOption = Annotated[
    Region, typer.Option(case_sensitive=False, help="Region of the original release.")
]
VersionOption = Annotated[
    str | None,
    typer.Option(help="Release version. Defaults to the latest for the chosen region."),
]

app = typer.Typer(help="Prepare Perfect World Mobile client builds.", no_args_is_help=True)
download_app = typer.Typer(help="Preview downloads of original files.", no_args_is_help=True)
patch_app = typer.Typer(help="Preview changes to original files.", no_args_is_help=True)
app.add_typer(download_app, name="download")
app.add_typer(patch_app, name="patch")


@app.command()
def versions(region: RegionOption = Region.GLOBAL) -> None:
    """Preview listing available releases for a region."""
    typer.echo(f"Preview list versions for {region.value}")


@download_app.command("apk")
def download_apk(
    destination: Annotated[
        Path, typer.Argument(help="Directory for the original APK and OBB files.")
    ],
    region: RegionOption = Region.GLOBAL,
    version: VersionOption = None,
) -> None:
    """Select a source APK and accompanying expansion files."""
    typer.echo(f"Preview download APK {version or 'latest'} ({region.value}) to {destination}")


@download_app.command("cdn")
def download_cdn(
    destination: Annotated[Path, typer.Argument(help="Directory for original CDN resources.")],
    region: RegionOption = Region.GLOBAL,
    version: VersionOption = None,
) -> None:
    """Select a compatible set of CDN resources."""
    typer.echo(f"Preview download CDN {version or 'latest'} ({region.value}) to {destination}")


@patch_app.command("apk")
def patch_apk(
    source: Annotated[Path, typer.Argument(help="Original APK file.")],
    output: Annotated[Path, typer.Argument(help="Path for the patched APK.")],
) -> None:
    """Select an original APK and an output for the patched APK."""
    typer.echo(f"Preview patch APK {source} to {output}")


@patch_app.command("cdn")
def patch_cdn(
    source: Annotated[Path, typer.Argument(help="Original CDN resource directory.")],
    output: Annotated[Path, typer.Argument(help="Directory for the patched CDN resources.")],
    add_locale: Annotated[str, typer.Option(help="Locale to add, such as ru.")],
) -> None:
    """Select a CDN directory and an additional locale."""
    typer.echo(f"Preview patch CDN {source} to {output} and add locale {add_locale}")
