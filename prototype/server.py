"""Run the local server from the prototype uv project."""

import sys
from pathlib import Path
from typing import Annotated

import typer

app = typer.Typer(add_completion=False)


def start_world(arguments: list[str]) -> None:
    """Load the existing server entry point from the same checkout."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
    try:
        from local_world import main

        main(arguments)
    finally:
        sys.path.pop(0)


@app.command(context_settings={"allow_extra_args": True})
def serve(
    ctx: typer.Context,
    state: Annotated[Path, typer.Option(help="SQLite database file.")],
    port: Annotated[int, typer.Option(min=0, max=65535, help="Local HTTP port.")] = 8060,
) -> None:
    """Start the local world. Pass additional server options after --."""
    start_world(["--state", str(state), "--port", str(port), *ctx.args])


if __name__ == "__main__":
    app()
