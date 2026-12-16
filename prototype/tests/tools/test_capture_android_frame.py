import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import capture_android_frame
from check_lab_space import GIB
from PIL import Image


class AndroidFrameTest(unittest.TestCase):
    def test_single_capture_labels_the_emulator_and_hides_hardware_serials(self):
        frame = BytesIO()
        Image.new("RGB", (640, 360), "green").save(frame, format="PNG")
        for serial, expected in (
            (b"emulator-5582\r\n", "emulator-5582"),
            (b"example-physical-serial\n", "Android device"),
        ):
            with self.subTest(device=expected), tempfile.TemporaryDirectory() as output:
                raw = Path(output) / "screen.png"
                calls = {
                    ("get-serialno",): serial,
                    ("shell", "dumpsys", "SurfaceFlinger"): b"GLES: Google, Google SwiftShader, OpenGL ES 3.0\n",
                    ("exec-out", "screencap", "-p"): frame.getvalue(),
                }
                with (
                    patch("sys.argv", ["capture_android_frame.py", "--serial", "selected", "--out", str(raw)]),
                    patch("check_lab_space.disk_usage", return_value=(8 * GIB, GIB, 7 * GIB)),
                    patch.object(capture_android_frame, "adb", side_effect=lambda command, *args: calls[args]),
                ):
                    capture_android_frame.main()
                self.assertEqual(raw.read_bytes(), frame.getvalue())
                with Image.open(raw.parent / "review" / raw.name) as review:
                    self.assertEqual(review.info.get("Device"), expected)
                    self.assertIn(expected, review.info["Description"])

    def test_capture_stops_before_adb_or_writes_when_out_of_space(self):
        with tempfile.TemporaryDirectory() as output:
            raw = Path(output) / "screen.png"
            with (
                patch.object(capture_android_frame, "require_free_space", side_effect=OSError("Low disk space")),
                patch.object(capture_android_frame, "adb") as adb,
            ):
                with self.assertRaisesRegex(OSError, "Low disk space"):
                    capture_android_frame.image(["adb"], raw, gles=None)
            adb.assert_not_called()
            self.assertEqual(list(raw.parent.iterdir()), [])
