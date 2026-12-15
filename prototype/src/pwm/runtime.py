"""Connect the installed command to the server modules in the source checkout."""

import sys
from contextlib import ExitStack
from pathlib import Path
from threading import Thread

import typer


def start_world(arguments: list[str], *, cdn_root: Path | None, cdn_port: int | None) -> None:
    """Run the world and stop the optional resource listener when it exits.

    Args:
        arguments: Command-line options for the existing world server.
        cdn_root: Explicit resource directory, or None to disable file serving.
        cdn_port: Resource listener port, or zero to allocate a free port.
    """
    with ExitStack() as stack:
        experiments = str(Path(__file__).resolve().parents[3] / "experiments")
        sys.path.insert(0, experiments)
        stack.callback(sys.path.remove, experiments)
        try:
            from local_world import main
            from serve_resources import ResourceServer
        except ModuleNotFoundError as error:
            if error.name not in {"local_world", "serve_resources"}:
                raise
            typer.echo('Run "uv run pwm" in the project directory of the source checkout.', err=True)
            raise typer.Exit(1) from error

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

        main(arguments)
