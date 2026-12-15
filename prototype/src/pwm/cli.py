"""Run the local PWMobile server."""

from pathlib import Path
from typing import Annotated

import typer

from pwm.runtime import start_world

app = typer.Typer(add_completion=False)


@app.command(context_settings={"allow_extra_args": True})
def serve(
    ctx: typer.Context,
    database: Annotated[Path, typer.Option(dir_okay=False, help="SQLite database path, for example data.db.")],
    api_port: Annotated[int, typer.Option(min=0, max=65535, help="HTTP or HTTPS API port.")] = 8060,
    game_port: Annotated[
        int | None, typer.Option(min=0, max=65535, help="Game TCP port. Requires a scene and mask.")
    ] = None,
    cdn_port: Annotated[
        int | None, typer.Option(min=0, max=65535, help="HTTP resource port. Defaults to 8080 with --cdn-root.")
    ] = None,
    cdn_root: Annotated[
        Path | None,
        typer.Option(exists=True, file_okay=False, resolve_path=True, help="Serve this resource directory over HTTP."),
    ] = None,
    allow_registration: Annotated[
        bool, typer.Option("--allow-registration", help="Allow local account registration.")
    ] = False,
) -> None:
    """Start the local world. Use port 0 for automatic allocation. Pass extra world options after --."""
    if cdn_port is not None and cdn_root is None:
        raise typer.BadParameter("--cdn-port requires --cdn-root")
    if cdn_root is not None:
        if database.resolve().is_relative_to(cdn_root):
            raise typer.BadParameter("Keep --database outside --cdn-root.")
        if cdn_port is None:
            cdn_port = 8080

    ports = [port for port in (api_port, game_port, cdn_port) if port]
    if len(ports) != len(set(ports)):
        raise typer.BadParameter("Each listener needs a different port or 0.")

    options = ["--state", str(database), "--port", str(api_port)]
    if game_port is not None:
        options.extend(["--game-port", str(game_port)])
    if allow_registration:
        options.append("--allow-registration")
    start_world([*ctx.args, *options], cdn_root=cdn_root, cdn_port=cdn_port)
