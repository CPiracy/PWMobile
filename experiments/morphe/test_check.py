"""Exercise the checks on synthetic ZIPs without a device or SDK."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from check import verify

PACKAGE = "package: name='lab.pwm.dialog' versionCode='1' versionName='1.0'\n"
LABELS = "application-label:'PWM Lab'\napplication-label-ru:'PWM Лаб'\n"


INTRO = "launchable-activity: name='lab.pwm.dialog.Intro'\n"
FORMS = "launchable-activity: name='lab.pwm.dialog.Lab'\n"


class LabelCheckTest(unittest.TestCase):
    """Reject no-ops, unintended changes and incomplete localization."""

    def setUp(self):
        """Create two small, disposable package fixtures."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.before = Path(folder.name) / "before.apk"
        self.after = Path(folder.name) / "after.apk"
        for path in (self.before, self.after):
            with ZipFile(path, "w") as archive:
                archive.writestr("AndroidManifest.xml", path.name)
                archive.writestr("resources.arsc", path.name)
                archive.writestr("classes.dex", "unchanged")

    def test_allowed_changes(self):
        """Accept exactly the two expected payload changes."""
        with patch("check.subprocess.check_output", side_effect=[PACKAGE + INTRO, PACKAGE + LABELS + FORMS]):
            verify("aapt2", self.before, self.after)

    def test_unchanged_or_extra_payload(self):
        """Catch a skipped patch and an unexpected file without running aapt2."""
        with self.assertRaisesRegex(ValueError, "Unexpected changes"):
            verify("aapt2", self.before, self.before)
        with ZipFile(self.after, "a") as archive:
            archive.writestr("classes2.dex", "unexpected")
        with self.assertRaisesRegex(ValueError, "classes2.dex"):
            verify("aapt2", self.before, self.after)

    def test_label_only_cannot_pass_as_a_dialog_patch(self):
        """Require a changed launcher for the practice APK and no launcher change for the control."""
        control = "package: name='test.control' versionCode='1' versionName='1.0'\n"
        for before, after in (
            (PACKAGE + INTRO, PACKAGE + LABELS + INTRO),
            (control + INTRO, control + LABELS + FORMS),
        ):
            with self.subTest(before=before), patch("check.subprocess.check_output", side_effect=[before, after]):
                with self.assertRaisesRegex(ValueError, "launcher"):
                    verify("aapt2", self.before, self.after)

    def test_bad_metadata(self):
        """Require version, both labels and the original permission set."""
        for report in (
            PACKAGE.replace("1.0", "1.1") + LABELS,
            PACKAGE + LABELS.splitlines()[0],
            PACKAGE + LABELS + "uses-permission: name='android.permission.INTERNET'",
        ):
            with (
                self.subTest(report=report),
                patch("check.subprocess.check_output", side_effect=[PACKAGE + INTRO, report + "\n" + FORMS]),
            ):
                with self.assertRaises(ValueError):
                    verify("aapt2", self.before, self.after)
