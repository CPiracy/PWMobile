"""Typer CLI for the locator: search, verify, modify.

The APK is a required positional on the top-level callback (ctx.obj), so
every subcommand receives it without repeating it. This mirrors the
iso_editor CLI shape: locator game.apk search, locator game.apk verify
0x74DE288, locator game.apk modify out.apk --offset 0x… --new ….

search prints JSON mapping absolute offset to mask value. verify prints the
raw 32-char value at an offset (paste-able into config). modify writes a new
value, repacks, and signs (temp keystore unless --sign is given).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich import print as rprint

from locator import il2cpp, masks, patch

app = typer.Typer(add_completion=False, no_args_is_help=True, options_metavar="")


def _parse_offset(text: str) -> int:
    """Parse an offset given as 0x… hex or decimal.

    Args:
        text: Offset string from the CLI.

    Returns:
        The integer offset.

    Raises:
        typer.BadParameter: If the string is not a valid integer literal.
    """
    try:
        return int(text, 0)
    except ValueError as exc:
        raise typer.BadParameter(f"invalid offset {text!r}") from exc


def _load_meta(apk: Path) -> bytes:
    """Read and return the metadata, exiting with an error if the APK is absent.

    Args:
        apk: Path to the APK from the callback.

    Returns:
        Raw global-metadata.dat bytes.
    """
    if not apk.exists():
        typer.secho(f"APK not found: {apk}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    return il2cpp.read_metadata(apk)


@app.command("search")
def search(
    ctx: typer.Context,
    shift: Annotated[int | None, typer.Option("--shift", help="Keep only entries at this 0-based position within their offset chain (0 = chain starts, incl. lone entries).")] = None,
) -> None:
    """Print uppercase 32-hex mask candidates as JSON.

    The output maps absolute offset (0x…) to mask value, ordered by offset.
    Consecutive offsets form a chain; --shift N keeps only entries that are
    the N-th in their chain (--shift 0 keeps every chain start, including
    lone entries — the clean, non-shifted spots). Pass an offset to verify
    or modify --offset.
    """
    meta = _load_meta(ctx.obj)
    result = masks.search_masks(meta)
    if shift is not None:
        result = masks.filter_by_shift(result, shift)
    rprint(json.dumps(result, indent=2))


@app.command("verify")
def verify(
    ctx: typer.Context,
    offset: Annotated[str, typer.Argument(help="Absolute offset (0x… or decimal).")],
) -> None:
    """Print the raw mask value at offset.

    The value is a bare 32-character string (no JSON) so it can be pasted
    directly into a config file.
    """
    meta = _load_meta(ctx.obj)
    off = _parse_offset(offset)
    raw = il2cpp.read_at(meta, off)[: masks.MASK_LEN]
    try:
        value = masks.decode_mask(raw)
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    typer.echo(value)


@app.command("modify")
def modify(
    ctx: typer.Context,
    output: Annotated[Path, typer.Argument(help="Output APK path.")],
    new: Annotated[str, typer.Option("--new", help="32-char replacement value.")],
    offset: Annotated[str | None, typer.Option("--offset", help="Target offset (0x… or decimal).")] = None,
    old: Annotated[str | None, typer.Option("--old", help="Existing value to match (find-by-value).")] = None,
    sign: Annotated[Path | None, typer.Option("--sign", help="Keystore; a temp one is generated if omitted.")] = None,
    password: Annotated[str | None, typer.Option("--pass", help="Keystore/key password.")] = None,
) -> None:
    """Replace a mask in the APK, repack, and sign.

    Provide --offset and/or --old to select the target (at least one is
    required; both together means the value at --offset is checked against
    --old first). --new is required. The result is written to output and
    signed (v1+v2).
    """
    meta = _load_meta(ctx.obj)
    if offset is None and old is None:
        typer.secho("one of --offset or --old is required", fg=typer.colors.RED, err=True)
        raise typer.Exit(2)
    if len(new) != masks.MASK_LEN:
        typer.secho(f"--new must be exactly {masks.MASK_LEN} chars", fg=typer.colors.RED, err=True)
        raise typer.Exit(2)

    new_bytes = new.encode("ascii")
    if offset is not None:
        off = _parse_offset(offset)
        if old is not None:
            current = il2cpp.read_at(meta, off)[: masks.MASK_LEN].decode("ascii", "replace")
            if current != old:
                typer.secho(
                    f"value at {offset} is {current!r}, expected {old!r}",
                    fg=typer.colors.RED, err=True,
                )
                raise typer.Exit(1)
        meta = il2cpp.write_at(meta, off, new_bytes)
    else:
        hits = il2cpp.find_value(meta, old.encode("ascii"))
        if len(hits) != 1:
            typer.secho(
                f"--old matched {len(hits)} location(s), expected exactly 1",
                fg=typer.colors.RED, err=True,
            )
            raise typer.Exit(1)
        meta = il2cpp.write_at(meta, hits[0], new_bytes)

    patch.repack(ctx.obj, output, meta)
    patch.sign(output, key=sign, password=password)
    typer.echo(f"wrote and signed {output}")


@app.callback()
def _main(
    ctx: typer.Context,
    apk: Annotated[Path, typer.Argument(help="Path to the Global APK.")],
) -> None:
    """Locate and modify Global XOR masks in an APK."""
    ctx.obj = apk


if __name__ == "__main__":
    _main()
