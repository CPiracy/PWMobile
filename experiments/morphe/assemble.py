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


def assemble(base, patch, output, entry=None):
    """Copy the unsigned application and patch assets before alignment.

    Args:
        base: APK produced by Morphe without a signature.
        patch: Global patch expansion archive.
        entry: Optional isolated HTTPS lesson files.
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
                    if entry:
                        merged.write(entry / "classes.dex", "classes7.dex")
                        merged.write(entry / "ca.pem", "assets/pwm/ca.pem")
                    for source, items in ((app, files), (data, assets)):
                        for item in items.values():
                            if entry and item.filename == "assets/bin/Data/level0" and (entry / "level0").is_file():
                                merged.writestr(item, (entry / "level0").read_bytes())
                                continue
                            if entry and item.filename == "resources.arsc":
                                old = b"https://patch.playperfectworld.com"
                                new = b"http://127.0.0.1:19547/pwm-res-v01"
                                raw = source.read(item)
                                if raw.count(old) != 1 or len(old) != len(new):
                                    raise ValueError("Unexpected Global CDN resource")
                                merged.writestr(item, raw.replace(old, new))
                                continue
                            if entry and item.filename == "assets/CG_FIRST.mp4":
                                with source.open(item) as reader, merged.open("assets/pwm/CG_FIRST.mp4", "w") as writer:
                                    shutil.copyfileobj(reader, writer, 1024 * 1024)
                                continue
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
    parser.add_argument("--entry", type=Path)
    args = parser.parse_args()
    assemble(args.base, args.patch, args.output, args.entry)
