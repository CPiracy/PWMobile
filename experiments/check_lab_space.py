#!/usr/bin/env python3
"""Check output and Windows host free space before a lab run."""

import argparse
import os
from pathlib import Path
from shutil import disk_usage


GIB = 1024 ** 3
CAPTURE_RESERVE = 5 * GIB


def windows_volume():
    if os.name == "nt":
        return Path(os.environ["SystemDrive"] + "\\")
    host = Path("/mnt/c")
    if os.environ.get("WSL_DISTRO_NAME") and host.is_mount():
        return host
    return None


def require_free_space(path, minimum=CAPTURE_RESERVE):
    directory = path.resolve()
    while not directory.exists():
        directory = directory.parent
    host = windows_volume()
    volumes = (directory,) if host is None else (directory, host)
    for volume in volumes:
        _, _, free = disk_usage(volume)
        if free < minimum:
            raise OSError(
                f"Low disk space at {volume}: {free / GIB:.2f} GiB free, {minimum / GIB:g} GiB required"
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, required=True, help="directory or file for the new run")
    parser.add_argument("--min-free-gib", type=int, default=5, help="required headroom in GiB")
    args = parser.parse_args()
    if args.min_free_gib < 1:
        parser.error("--min-free-gib must be positive")
    try:
        require_free_space(args.path, args.min_free_gib * GIB)
    except OSError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
