"""Prepare the local Global 252 preview from the owner's APK and sprite catalog."""

import argparse
import hashlib
import io
import json
import shutil
import sys
import zipfile
from dataclasses import asdict
from pathlib import Path

import UnityPy

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "centered"))
from layout import Layout


def scene_assets(apk):
    """Read the background halves and dialog typeface from the original Unity assets."""
    with zipfile.ZipFile(apk) as archive:
        data = b"".join(
            archive.read(f"assets/bin/Data/sharedassets0.assets.split{i}")
            for i in range(7)
        )
    assets = {}
    for obj in UnityPy.load(data).objects:
        if obj.path_id in (12, 17):
            texture = obj.read()
            stream = io.BytesIO()
            texture.image.save(stream, format="PNG")
            assets[texture.m_Name.rsplit("_", 1)[1]] = stream.getvalue()
        elif obj.path_id == 33:
            assets["font"] = bytes(obj.read().m_FontData)
    if set(assets) != {"left", "right", "font"}:
        raise ValueError("Missing Global 252 textures or font")
    return assets


def main():
    """Rebuild the bundled Global 252 art and layout defaults."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("catalog", type=Path)
    args = parser.parse_args()
    with args.apk.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != ("aff0d52a2b4185064058c14da4d330ff7fe9034e1fa919b012f186444b95283a"):
        raise ValueError("Expected Global 252 com.pwrd.pwm.apk")
    catalog = args.catalog.resolve()
    data = (catalog / "sprites.js").read_text(encoding="utf-8").removeprefix("const D=")
    sprites = json.loads(data)
    if (
        sprites[20055]["n"] != "common_x_frame_03"
        or sprites[13007]["n"] != "Enhance_titleLine"
    ):
        raise ValueError("Expected the Global 252 sprite catalog")
    out = ROOT / "assets"
    out.mkdir(exist_ok=True)
    for name in sorted({s["f"] for s in sprites}):
        path = catalog / "textures" / name
        if path.parent != catalog / "textures" or not path.is_file():
            raise ValueError(name)
        shutil.copyfile(path, out / name)
    for key, content in scene_assets(args.apk).items():
        suffix = ".ttf" if key == "font" else ".png"
        (out / (key + suffix)).write_bytes(content)
    data = json.dumps(
        {"layout": asdict(Layout()), "sprites": sprites},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    (out / "catalog.js").write_text(
        f"window.art={data};\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    main()
