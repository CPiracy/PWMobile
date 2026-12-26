"""Run the local PWMobile server."""

from pathlib import Path
from typing import Annotated

import typer

from pwm.config.base import resolve_configured_path
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.runtime import start_world

app = typer.Typer(add_completion=False)


@app.command(context_settings={"allow_extra_args": True})
def serve(
    ctx: typer.Context,
    config: Annotated[
        list[Path] | None,
        typer.Option(exists=True, dir_okay=False, resolve_path=True, help="Repeat for each TOML file."),
    ] = None,
    database: Annotated[
        Path | None, typer.Option(dir_okay=False, help="SQLite database path, for example data.db.")
    ] = None,
    api_port: Annotated[int | None, typer.Option(min=0, max=65535, help="HTTP or HTTPS API port.")] = None,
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
        bool | None,
        typer.Option("--allow-registration/--no-allow-registration", help="Allow local account registration."),
    ] = None,
    check_acceptance_profile: Annotated[
        bool, typer.Option(help="Check authored acceptance data without opening listeners or the database.")
    ] = False,
    check_trade_catalogs: Annotated[
        bool, typer.Option(help="Check authored virtual trade catalogue coverage without opening the world.")
    ] = False,
) -> None:
    """Start the local world. Use port 0 for automatic allocation. Pass extra world options after --."""
    try:
        files = ConfigFiles.load(config or [])
        scenario = resolve_scenario(files) if config else None
    except (OSError, ValueError) as error:
        raise typer.BadParameter(str(error), param_hint="--config") from error
    for path, source in files.owners.items():
        if path[0] == "quests":
            raise typer.BadParameter(f"{source.name}: {'.'.join(path)} is editor-only.", param_hint="--config")
    if files.model.game.private_energy:
        raise typer.BadParameter(
            "game.private_energy must be 0 until private chat supports payment.", param_hint="--config"
        )
    server = files.model.server
    if database is None and server.database:
        database = files.owners["server", "database"].parent / server.database
    if database is None or database.is_dir():
        raise typer.BadParameter("Provide a database file via --database or server.database.")
    if cdn_root is None and server.cdn_root:
        owner = files.owners["server", "cdn_root"]
        configured_root = owner.parent / server.cdn_root
        try:
            cdn_root = resolve_configured_path(configured_root)
            is_directory = cdn_root.is_dir()
        except (OSError, ValueError) as error:
            raise typer.BadParameter(
                f"{owner}: server.cdn_root invalid path {str(configured_root)!r}: {error}",
                param_hint="--config",
            ) from error
        if not is_directory:
            raise typer.BadParameter(
                f"{owner}: server.cdn_root must be an existing directory: {cdn_root}",
                param_hint="--config",
            )
    if api_port is None:
        api_port = server.api_port if server.api_port is not None else 8060
    if game_port is None:
        game_port = server.game_port
    if cdn_port is None:
        cdn_port = server.cdn_port
    if allow_registration is None:
        allow_registration = bool(server.allow_registration)
    if cdn_port is not None and cdn_root is None:
        raise typer.BadParameter("--cdn-port requires --cdn-root")
    if cdn_root is not None:
        if any(path.is_relative_to(cdn_root) for path in config or []):
            raise typer.BadParameter("Keep --config files outside --cdn-root.")
        if database.resolve().is_relative_to(cdn_root):
            raise typer.BadParameter("Keep --database outside --cdn-root.")
        if cdn_port is None:
            cdn_port = 8080

    ports = [port for port in (api_port, game_port, cdn_port) if port]
    if len(ports) != len(set(ports)):
        raise typer.BadParameter("Each listener needs a different port or 0.")

    start_world(
        ctx.args,
        database=database,
        api_port=api_port,
        game_port=game_port,
        allow_registration=allow_registration,
        cdn_root=cdn_root,
        cdn_port=cdn_port,
        **({"check_acceptance_profile": True} if check_acceptance_profile else {}),
        **({"check_trade_catalogs": True} if check_trade_catalogs else {}),
        **({"settings": files.model, "scenario": scenario} if config else {}),
    )
