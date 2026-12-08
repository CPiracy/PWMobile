#!/usr/bin/env python3
"""Capture an Android screen with its active GLES renderer identified."""

import argparse
from io import BytesIO
from pathlib import Path
import re
import subprocess

from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

from check_lab_space import require_free_space


PNG_HEADER = b"\x89PNG\r\n\x1a\n"


def add_device_arguments(parser):
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--serial", help="ADB serial of the isolated Android")
    target.add_argument("--device-wrapper", type=Path, help="Bash script forwarding ADB to the isolated Android")


def adb_command(args):
    return ["bash", str(args.device_wrapper.resolve())] if args.device_wrapper else ["adb", "-s", args.serial]


def adb(command, *args):
    return subprocess.run(
        [*command, *map(str, args)], check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, timeout=25
    ).stdout


def read_device(command):
    serial = adb(command, "get-serialno").decode("utf-8", errors="replace").strip()
    return serial if re.fullmatch(r"emulator-\d+", serial) else "Android device"


def read_gles(command):
    report = adb(command, "shell", "dumpsys", "SurfaceFlinger").decode("utf-8", errors="replace")
    for line in report.splitlines():
        if line.lstrip().startswith("GLES:"):
            return line.split(":", 1)[1].strip() or None
    return None


def renderer_label(gles):
    if gles is None:
        return "GLES · unknown"
    vendor, separator, details = gles.partition(", ")
    renderer = details.partition(", OpenGL")[0] if separator else gles
    name = renderer.casefold()
    if "swiftshader" in name:
        renderer = "SwiftShader"
    elif "llvmpipe" in name:
        renderer = "Mesa llvmpipe"
    elif "mesa" in vendor.casefold() and "mesa" not in name:
        renderer = f"Mesa {renderer}"
    return f"GLES · {renderer}"


def image(command, path, *, gles, device=None):
    """Capture the selected Android screen and write both output files.

    Check disk headroom before requesting the screen. The captured PNG is also
    passed to the shared writer used by runners that defer disk writes until cleanup.

    Args:
        command: ADB executable and arguments selecting the device.
        path: Destination for the unmodified PNG.
        gles: GLES renderer reported by the selected device, or None.
        device: Optional identifier shown on the review copy.

    Returns:
        The width and height of the captured screen in pixels.

    Raises:
        OSError: The destination could not be used or had insufficient space.
        subprocess.CalledProcessError: ADB could not capture the screen.
        ValueError: ADB returned an invalid PNG.
    """
    require_free_space(path)
    frame = adb(command, "exec-out", "screencap", "-p")
    return save_image(frame, path, gles=gles, device=device)


def save_image(frame, path, *, gles, device=None):
    """Write an Android PNG and a separate captioned review copy.

    Preserve the original PNG for automated image comparisons. Put the display
    and emulator labels below the screen in the review copy.

    Args:
        frame: Bytes of the original Android PNG.
        path: Destination for the original PNG.
        gles: GLES renderer reported by the selected device, or None.
        device: Optional identifier shown below the screen.

    Returns:
        The width and height of the original screen in pixels.

    Raises:
        OSError: An output file could not be written or the PNG could not be decoded.
        ValueError: The frame header is invalid.
    """
    if not frame.startswith(PNG_HEADER) or frame[12:16] != b"IHDR":
        raise ValueError(f"Invalid Android screenshot for {path.name}")
    review_path = path.parent / "review" / path.name
    review_path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(frame)

    label = renderer_label(gles)
    font = ImageFont.load_default(size=18)
    metadata = PngImagePlugin.PngInfo()
    metadata.add_itxt("GLES", gles or "unknown")
    if device:
        metadata.add_text("Device", device)
        label = f"{label}  |  {device}"
    metadata.add_itxt("Description", label)
    with Image.open(BytesIO(frame)) as source:
        width, height = source.size
        caption = label
        if font.getlength(caption) > width - 24:
            while caption and font.getlength(caption + "…") > width - 24:
                caption = caption[:-1]
            caption += "…"
        review = Image.new("RGBA", (width, height + 32), "#151a22")
        review.paste(source, (0, 0))
        ImageDraw.Draw(review).text((12, height + 16), caption, anchor="lm", font=font, fill="#f5f7fa")
        review.save(review_path, pnginfo=metadata, icc_profile=source.info.get("icc_profile"))
    return width, height


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="file path for the original PNG")
    add_device_arguments(parser)
    args = parser.parse_args()
    command = adb_command(args)
    image(command, args.out, gles=read_gles(command), device=read_device(command))


if __name__ == "__main__":
    main()
