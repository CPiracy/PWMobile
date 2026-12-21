#!/usr/bin/env python3
"""Estimate storage for unique PNG captures using exact decoded pixel hashes."""

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter, process_time

from PIL import Image


def pixel_key(path):
    """Hash the dimensions and decoded RGBA pixels of a PNG capture.

    Pillow converts 16-bit RGB PNGs to 8-bit RGB on decoding. Reject 16-bit
    PNGs and animations to avoid treating distinct original pixels as equal.

    Args:
        path: Path to the PNG capture.

    Returns:
        Image dimensions and SHA-256 digest of the RGBA bytes.

    Raises:
        ValueError: The capture uses 16-bit samples or contains multiple frames.
    """
    with Image.open(path, formats=["PNG"]) as frame:
        with path.open("rb") as source:
            bit_depth = source.read(25)[24]
        if bit_depth == 16 or frame.n_frames != 1:
            raise ValueError(
                f"Expected a single PNG frame with at most 8 bits per sample: {path}"
            )
        pixels = frame.convert("RGBA").tobytes()
        return frame.size, hashlib.sha256(pixels).digest()


def build_manifest(directory):
    """Group the original captures recursively without modifying any files.

    The first relative path in lexical order represents each set of equal
    frames. The byte estimate counts the original PNG of each representative.

    Args:
        directory: Root of the capture series.

    Returns:
        JSON-compatible counts, estimated byte usage, elapsed and CPU time
        and a mapping from relative capture paths to their representatives.

    Raises:
        NotADirectoryError: The series directory does not exist or is not a directory.
    """
    start = perf_counter()
    cpu_start = process_time()
    if not directory.is_dir():
        raise NotADirectoryError(directory)
    paths = sorted(
        path.relative_to(directory)
        for path in directory.rglob("*")
        if path.suffix.casefold() == ".png"
        and not any(
            part.casefold() == "review"
            for part in path.relative_to(directory).parts[:-1]
        )
        and path.is_file()
    )
    representatives = {}
    frames = {}
    bytes_before = bytes_after = 0
    for relative_path in paths:
        path = directory / relative_path
        name = relative_path.as_posix()
        size = path.stat().st_size
        key = pixel_key(path)
        bytes_before += size
        if key not in representatives:
            representatives[key] = name
            bytes_after += size
        frames[name] = representatives[key]
    return {
        "frame_count": len(frames),
        "unique_count": len(representatives),
        "duplicate_count": len(frames) - len(representatives),
        "bytes_before": bytes_before,
        "bytes_after": bytes_after,
        "elapsed_seconds": perf_counter() - start,
        "cpu_seconds": process_time() - cpu_start,
        "frames": frames,
    }


def main():
    """Print the deduplication report as JSON to standard output."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory",
        type=Path,
        help="Capture series directory (review copies are excluded)",
    )
    args = parser.parse_args()
    print(json.dumps(build_manifest(args.directory), indent=2))


if __name__ == "__main__":
    main()
