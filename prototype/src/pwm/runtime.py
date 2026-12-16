"""Coordinate the local HTTP, game and resource listeners."""

from contextlib import ExitStack
from pathlib import Path
from threading import Thread

import typer

from pwm.api import local_world
from pwm.cdn.server import ResourceServer


def start_world(
    arguments: list[str],
    *,
    database: Path,
    api_port: int,
    game_port: int | None,
    allow_registration: bool,
    cdn_root: Path | None,
    cdn_port: int | None,
) -> None:
    """Run the world and stop the optional resource listener when it exits.

    Args:
        arguments: Extra scenario settings passed after the command separator.
        database: SQLite file for persistent world state.
        api_port: World API port.
        game_port: Optional game TCP listener port.
        allow_registration: Enable local account creation for this run.
        cdn_root: Public resource directory, or None to disable file serving.
        cdn_port: Resource listener port, or zero to allocate a free port.
    """
    with ExitStack() as stack:
        if cdn_root is not None:
            try:
                cdn = stack.enter_context(ResourceServer(("127.0.0.1", cdn_port), "localhost", [("/", cdn_root)]))
            except (OSError, ValueError) as error:
                raise typer.BadParameter(f"Cannot start CDN: {error}") from error
            worker = Thread(target=cdn.serve_forever)
            worker.start()
            stack.callback(worker.join)
            stack.callback(cdn.shutdown)
            print(f"http://localhost:{cdn.server_port}", flush=True)

        local_world.main(
            arguments,
            database=database,
            api_port=api_port,
            game_port=game_port,
            allow_registration=allow_registration,
        )
