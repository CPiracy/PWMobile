"""Merge the Global startup assets into the unsigned Morphe output."""

import argparse
import shutil
import zipfile
from pathlib import Path


def entries(archive):
    """Return unique, safe paths and reject archive traversal."""
    paths = {}
    for item in archive.infolist():
        name = item.filename
        if name in paths or "\\" in name or any(part in {"", ".", ".."} for part in name.rstrip("/").split("/")):
            raise ValueError(f"Invalid or duplicate path: {name}")
        paths[name] = item
    return paths


def assemble(base, patch, output):
    """Copy the unsigned application and patch assets before alignment.

    Args:
        base: APK produced by Morphe without a signature.
        patch: Global patch expansion archive.
        output: New APK path. Existing files are never replaced.

    Raises:
        ValueError: The inputs overlap or lack the expected layout.
        FileExistsError: The output path is already in use.
    """
    with zipfile.ZipFile(base) as app, zipfile.ZipFile(patch) as data:
        files = entries(app)
        assets = entries(data)
        assets.pop("unity_obb_guid", None)
        if "assets/ResData/common/table.data" not in assets or any(not p.startswith("assets/") for p in assets):
            raise ValueError("Expected Global patch assets")
        if overlap := files.keys() & assets.keys():
            raise ValueError(f"Overlapping path: {min(overlap)}")
        with output.open("xb") as target:
            try:
                with zipfile.ZipFile(target, "w", allowZip64=False) as merged:
                    for source, items in ((app, files), (data, assets)):
                        for item in items.values():
                            with source.open(item) as reader, merged.open(item, "w") as writer:
                                shutil.copyfileobj(reader, writer, 1024 * 1024)
            except BaseException:
                target.close()
                output.unlink()
                raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("patch", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    assemble(args.base, args.patch, args.output)
