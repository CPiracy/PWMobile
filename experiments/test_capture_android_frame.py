from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import capture_android_frame


class AndroidFrameTest(unittest.TestCase):
    def test_single_capture_labels_the_emulator_and_hides_hardware_serials(self):
        frame = BytesIO()
        Image.new("RGB", (640, 360), "green").save(frame, format="PNG")
        for serial, expected in ((b"emulator-5582\r\n", "emulator-5582"),
                                 (b"example-physical-serial\n", "Android device")):
            with self.subTest(device=expected), tempfile.TemporaryDirectory() as output:
                raw = Path(output) / "screen.png"
                calls = {
                    ("get-serialno",): serial,
                    ("shell", "dumpsys", "SurfaceFlinger"): b"GLES: Google, Google SwiftShader, OpenGL ES 3.0\n",
                    ("exec-out", "screencap", "-p"): frame.getvalue(),
                }
                with patch("sys.argv", ["capture_android_frame.py", "--serial", "selected", "--out", str(raw)]), \
                        patch.object(capture_android_frame, "adb", side_effect=lambda command, *args: calls[args]):
                    capture_android_frame.main()
                self.assertEqual(raw.read_bytes(), frame.getvalue())
                with Image.open(raw.parent / "review" / raw.name) as review:
                    self.assertEqual(review.info.get("Device"), expected)
                    self.assertIn(expected, review.info["Description"])
