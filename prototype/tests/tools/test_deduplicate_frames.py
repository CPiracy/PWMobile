"""Exercise the frame deduplication CLI on synthetic PNG captures."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

SCRIPT = Path(__file__).resolve().parents[3] / "experiments/deduplicate_frames.py"


@pytest.fixture
def capture_series(tmp_path):
    """Create equal pixels in different encodings, distinct pixels and review copies.

    Args:
        tmp_path: Private directory for the synthetic series.

    Returns:
        Directory containing the PNG captures and unrelated inputs.
    """
    root = tmp_path / "captures"
    root.mkdir()
    image = Image.new("RGB", (6, 8), (12, 34, 56))
    image.save(root / "001.png", compress_level=0)
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("capture", "second")
    image.convert("RGBA").save(root / "002.PNG", pnginfo=metadata)
    Image.new("RGB", (8, 6), (12, 34, 56)).save(root / "003.png")
    image = image.convert("RGBA")
    image.putpixel((0, 0), (12, 34, 56, 254))
    image.save(root / "004.png")
    nested = root / "scene"
    nested.mkdir()
    Image.new("RGB", (6, 8), (12, 34, 56)).save(nested / "005.png")
    (nested / "review").mkdir()
    (nested / "review" / "001.png").write_bytes(b"not a capture")
    (root / "notes.json").write_text("{}", encoding="utf-8")
    return root


def test_reports_pixel_duplicates_and_preserves_every_original(capture_series):
    """Identify identical decoded pixels, including differently encoded PNGs.

    Args:
        capture_series: Synthetic capture tree.
    """
    before = {path: path.read_bytes() for path in capture_series.rglob("*") if path.is_file()}
    result = subprocess.run([sys.executable, SCRIPT, capture_series], capture_output=True, check=True, text=True)
    report = json.loads(result.stdout)

    assert report["frame_count"] == 5
    assert report["unique_count"] == 3
    assert report["duplicate_count"] == 2
    assert report["frames"] == {
        "001.png": "001.png",
        "002.PNG": "001.png",
        "003.png": "003.png",
        "004.png": "004.png",
        "scene/005.png": "001.png",
    }
    assert report["bytes_before"] == sum(len(before[capture_series / path]) for path in report["frames"])
    assert report["bytes_after"] == sum(
        len(before[capture_series / path]) for path in ("001.png", "003.png", "004.png")
    )
    assert report["elapsed_seconds"] >= 0
    assert report["cpu_seconds"] >= 0
    assert {path: path.read_bytes() for path in capture_series.rglob("*") if path.is_file()} == before


def test_empty_series_reports_zero_counts(tmp_path):
    """Return a JSON report for a series with no original captures.

    Args:
        tmp_path: Empty input directory.
    """
    result = subprocess.run([sys.executable, SCRIPT, tmp_path], capture_output=True, check=True, text=True)
    report = json.loads(result.stdout)
    for key in ("frame_count", "unique_count", "duplicate_count", "bytes_before", "bytes_after"):
        assert report[key] == 0
    assert report["frames"] == {}


@pytest.mark.parametrize("kind", ["corrupt", "high_bit_depth", "animated"])
def test_unsupported_png_does_not_produce_an_incorrect_manifest(tmp_path, kind):
    """Reject inputs that cannot be compared exactly as single 8-bit frames.

    Args:
        tmp_path: Private input directory.
        kind: Invalid or unsupported PNG representation.
    """
    frame = tmp_path / "frame.png"
    match kind:
        case "corrupt":
            frame.write_bytes(b"not a PNG")
        case "high_bit_depth":
            Image.new("I;16", (3, 5), 256).save(frame)
        case "animated":
            Image.new("RGB", (3, 5), "red").save(
                frame, save_all=True, append_images=[Image.new("RGB", (3, 5), "blue")], duration=100
            )
    before = frame.read_bytes()
    result = subprocess.run([sys.executable, SCRIPT, tmp_path], capture_output=True, text=True)
    assert result.returncode != 0
    assert not result.stdout
    assert "frame.png" in result.stderr

    assert frame.read_bytes() == before
