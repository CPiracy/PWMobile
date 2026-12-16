import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_lab_space import require_free_space


class LabSpaceTest(unittest.TestCase):
    def test_checks_nearest_existing_directory_for_new_run(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root).resolve()
            with (
                patch("check_lab_space.windows_volume", return_value=None),
                patch("check_lab_space.disk_usage", return_value=(200, 80, 120)) as usage,
            ):
                require_free_space(directory / "new" / "frames", 120)
            usage.assert_called_once_with(directory)

    def test_checks_host_volume_even_when_wsl_has_room(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root).resolve()
            host = directory / "windows-host"
            host.mkdir()
            with (
                patch("check_lab_space.windows_volume", return_value=host),
                patch("check_lab_space.disk_usage", side_effect=[(200, 80, 120), (200, 190, 10)]),
            ):
                with self.assertRaisesRegex(OSError, "windows-host"):
                    require_free_space(directory, 90)
