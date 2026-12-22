#!/usr/bin/env python3
"""Save a verified SQLite snapshot of a running local world to a new file."""

import argparse
import math
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

SQLITE_SIDECARS = ("-wal", "-shm", "-journal")


def backup_world(source: Path, destination: Path, *, timeout: float = 30) -> None:
    """Copy committed pages, including WAL changes, and publish without replacement.

    The destination directory holds both the private staging file and its
    final hard link. Readers see the file only after SQLite closes it.

    Args:
        source: Existing world database, opened read-only.
        destination: New snapshot path in an existing private directory.
        timeout: Maximum seconds allowed for the SQLite page copy.

    Raises:
        OSError: A file cannot be accessed or the output name is in use.
        TimeoutError: The page copy exceeded its deadline.
        ValueError: Invalid deadline or file name, unexpected schema or failed integrity check.
        sqlite3.Error: SQLite cannot read, copy or check the world.
    """
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Use a positive finite copy timeout")
    if destination.name.lower().endswith(SQLITE_SIDECARS):
        raise ValueError("Snapshot name is reserved for SQLite journals")
    uri = source.resolve(strict=True).as_uri() + "?mode=ro"
    deadline = monotonic() + timeout

    def check_deadline(status, remaining, total):
        """Stop a stalled backup, including repeated SQLITE_BUSY callbacks.

        Args:
            status: SQLite result code for this step.
            remaining: Pending pages in the source.
            total: Current database size in pages.
        """
        if monotonic() >= deadline:
            raise TimeoutError("World snapshot copy timed out")

    with TemporaryDirectory(dir=destination.parent) as directory:
        staged = Path(directory) / "snapshot.db"
        staged.touch(mode=0o600)
        with closing(sqlite3.connect(uri, uri=True, timeout=0)) as reader, closing(sqlite3.connect(staged)) as copy:
            reader.backup(copy, pages=256, progress=check_deadline, sleep=min(timeout, 0.05))
            tables = {name for (name,) in copy.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            if not {"characters", "alembic_version"} <= tables:
                raise ValueError("Expected a versioned world database")
            if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Snapshot failed SQLite integrity check")
            if copy.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("Snapshot failed foreign key check")
        for suffix in SQLITE_SIDECARS:
            sibling = destination.with_name(destination.name + suffix)
            if os.path.lexists(sibling):
                raise FileExistsError(f"Existing SQLite sidecar: {sibling}")
        os.link(staged, destination)


def main():
    """Create one offline restore point without starting or migrating the server."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="existing world database")
    parser.add_argument("destination", type=Path, help="unused path for the verified copy")
    parser.add_argument("--timeout", type=float, default=30, help="page copy deadline in seconds (default: 30)")
    args = parser.parse_args()
    try:
        backup_world(args.source, args.destination, timeout=args.timeout)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
